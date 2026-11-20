"""回放数据源（P1 骨架）。

- 录制格式：JSONL，每行一个 :meth:`EventEnvelope.to_dict` 输出。
- 回放时会**重新封装**（re-wrap）：session_id 换成回放会话、source_mode
  置为 replay、时间戳平移到当前时钟；但 ``origin`` 保留录制时的原始
  模式与源 ID，``event_id`` 原样保留，保证可追溯到录制事件。
- P6 将在之上增加暂停/恢复/跳转/变速；本阶段只提供顺序重放。
"""

from __future__ import annotations

import json
from pathlib import Path

from echomeet.core.errors import ProtocolError
from echomeet.core.events import EventEnvelope
from echomeet.core.session import Session
from echomeet.core.status import SourceMode
from echomeet.core.timebase import now_monotonic_ns, now_utc
from echomeet.sources.base import DataSource
from echomeet.sources.bus import EventBus


def write_recording(path: Path | str, envelopes: list[EventEnvelope]) -> int:
    """把事件序列写入 JSONL 录制文件，返回写入条数。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as f:
        for envelope in envelopes:
            f.write(json.dumps(envelope.to_dict(), ensure_ascii=False))
            f.write("\n")
    return len(envelopes)


def load_recording(path: Path | str) -> list[EventEnvelope]:
    """读取 JSONL 录制文件为事件列表（原始时间戳与来源原样保留）。"""
    path = Path(path)
    envelopes: list[EventEnvelope] = []
    with path.open("r", encoding="utf-8") as f:
        for line_no, line in enumerate(f, start=1):
            if not line.strip():
                continue
            try:
                envelopes.append(EventEnvelope.from_dict(json.loads(line)))
            except ProtocolError as exc:
                raise ProtocolError(f"录制文件 {path} 第 {line_no} 行非法：{exc}") from exc
    return envelopes


class ReplaySource(DataSource):
    """顺序重放录制文件。

    时间戳平移规则：保持录制内的相对时序（``monotonic_ns - base``），
    有效期按录制时的剩余寿命（``expires - monotonic``）重新计算，
    避免回放事件因旧时间戳被误判为过期。
    """

    mode = SourceMode.REPLAY

    def __init__(self, recording_path: Path | str, source_id: str = "replay:file") -> None:
        super().__init__(source_id)
        self._path = Path(recording_path)
        self._recorded: list[EventEnvelope] = load_recording(self._path)
        self._cursor = 0

    @property
    def recorded_count(self) -> int:
        return len(self._recorded)

    @property
    def recording_path(self) -> Path:
        return self._path

    def start(self, bus: EventBus) -> None:
        """开始回放（P1：同步顺序发布；P6 改为可暂停的调度器）。"""
        if self._session is None:
            raise ValueError("ReplaySource.start 前必须 bind(session)")
        self.publish_due(bus)

    def stop(self) -> None:
        self._cursor = 0

    def publish_due(self, bus: EventBus) -> list[EventEnvelope]:
        """发布尚未回放的全部事件，返回发布的回放事件列表。"""
        if self._session is None:
            raise ValueError("ReplaySource 未绑定会话")
        published: list[EventEnvelope] = []
        base = self._recorded[0].monotonic_ns if self._recorded else 0
        now = now_monotonic_ns()
        utc = now_utc()
        while self._cursor < len(self._recorded):
            original = self._recorded[self._cursor]
            replayed = self._rewrap(original, base, now, utc)
            bus.publish(replayed)
            published.append(replayed)
            self._cursor += 1
        return published

    def _rewrap(
        self,
        original: EventEnvelope,
        base_ns: int,
        now_ns: int,
        utc,
    ) -> EventEnvelope:
        """重新封装为回放事件，保留 event_id 与原始采集来源。"""
        shifted = now_ns + (original.monotonic_ns - base_ns)
        lifetime = (
            original.expires_monotonic_ns - original.monotonic_ns
            if original.expires_monotonic_ns is not None
            else None
        )
        return EventEnvelope(
            event_id=original.event_id,
            session_id=self._session.session_id,
            sequence=self.next_sequence(),
            event_type=original.event_type,
            source_mode=SourceMode.REPLAY,
            source_id=self._source_id,
            monotonic_ns=shifted,
            utc=utc,
            coordinate_frame=original.coordinate_frame,
            calibration_id=original.calibration_id,
            confidence=original.confidence,
            expires_monotonic_ns=(shifted + lifetime) if lifetime is not None else None,
            payload=original.payload,
            origin=original.origin,
        )
