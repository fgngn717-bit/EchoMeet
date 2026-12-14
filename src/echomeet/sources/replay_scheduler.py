"""同步回放调度器（P6/G5）。

在 P1 的 :class:`~echomeet.sources.replay.ReplaySource`（顺序重放）之上增加：

- **暂停 / 恢复**：暂停期间 ``tick()`` 不发布任何事件；
- **变速**：0.25×–4×，用"录制时间轴上的游标"实现，而不是改事件时间戳间隔；
- **跳时间**：跳到录制时间轴任意位置，并把游标对齐到该时刻的第一条事件；
- **跳转必须清空过期 HUD 状态**：跳转时通过回调通知订阅者
  （UI 用它清空雷达点/字幕），因为旧时刻的可视化状态在新时刻已失效。

时间轴模型：``position_ns`` = 相对录制起点的纳秒偏移。``tick(wall_ns)``
按 ``(wall_ns - last_wall) * speed`` 推进 position，并发布所有
``record_monotonic_ns - base <= position`` 的事件。

**位置单调性**：``seek`` 可以后退，这时序号仍单调递增（回放会话自己的序号），
所以总线不会因序号回退而拒绝。
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable

from echomeet.core.errors import ProtocolError
from echomeet.core.events import EventEnvelope
from echomeet.core.session import Session
from echomeet.core.status import SourceMode
from echomeet.core.timebase import now_monotonic_ns, now_utc
from echomeet.sources.base import DataSource
from echomeet.sources.bus import EventBus
from echomeet.sources.replay import load_recording

SPEED_MIN = 0.25
SPEED_MAX = 4.0


class PlaybackState(str, Enum):
    """回放状态机状态。"""

    IDLE = "idle"
    PLAYING = "playing"
    PAUSED = "paused"
    FINISHED = "finished"


@dataclass
class PlaybackStatus:
    """回放状态快照（供 UI 显示）。"""

    state: PlaybackState = PlaybackState.IDLE
    position_ns: int = 0
    duration_ns: int = 0
    speed: float = 1.0
    published: int = 0
    cleansed_on_seek: int = 0

    @property
    def position_ms(self) -> int:
        return self.position_ns // 1_000_000

    @property
    def duration_ms(self) -> int:
        return self.duration_ns // 1_000_000

    @property
    def progress_ratio(self) -> float:
        if self.duration_ns <= 0:
            return 0.0
        return min(1.0, self.position_ns / self.duration_ns)

    def describe(self) -> str:
        label = {
            PlaybackState.IDLE: "未开始",
            PlaybackState.PLAYING: "回放中",
            PlaybackState.PAUSED: "已暂停",
            PlaybackState.FINISHED: "回放结束",
        }[self.state]
        return (
            f"{label} {self.position_ms} / {self.duration_ms} ms"
            f"（{self.speed:g}×），已发布 {self.published} 条"
        )


@dataclass
class SeekResult:
    """一次跳转的结果。"""

    requested_ns: int
    actual_ns: int
    index: int
    cleared: bool


class ReplayScheduler(DataSource):
    """可暂停/跳转/变速的同步回放源。"""

    mode = SourceMode.REPLAY

    def __init__(
        self,
        recording_path: Path | str,
        source_id: str = "replay:scheduler",
        *,
        on_seek: Callable[[SeekResult], None] | None = None,
        prepare_event: Callable[[EventEnvelope], EventEnvelope] | None = None,
    ) -> None:
        super().__init__(source_id)
        self._path = Path(recording_path)
        self._recorded: list[EventEnvelope] = load_recording(self._path)
        if not self._recorded:
            raise ProtocolError(f"录制文件为空，无法回放：{self._path}")
        self._base_ns = self._recorded[0].monotonic_ns
        self._offsets: list[int] = [
            e.monotonic_ns - self._base_ns for e in self._recorded
        ]
        self._on_seek = on_seek
        self._prepare_event = prepare_event
        self._status = PlaybackStatus(
            position_ns=0, duration_ns=self._offsets[-1] if self._offsets else 0
        )
        self._cursor = 0
        self._last_wall_ns: int | None = None
        self._utc = now_utc()

    # ---- 属性 ----

    @property
    def status(self) -> PlaybackStatus:
        return self._status

    @property
    def recording_path(self) -> Path:
        return self._path

    @property
    def event_count(self) -> int:
        return len(self._recorded)

    # ---- 生命周期 ----

    def start(self, bus: EventBus | None = None) -> None:
        """准备回放（不立即发布）。``bus`` 可在 :meth:`tick` 时再提供。"""
        if self._session is None:
            raise ValueError("ReplayScheduler.start 前必须 bind(session)")
        self._status.state = PlaybackState.PLAYING
        self._last_wall_ns = now_monotonic_ns()

    def stop(self) -> None:
        self._status.state = PlaybackState.IDLE
        self._last_wall_ns = None

    # ---- 播放控制 ----

    def pause(self) -> None:
        if self._status.state is PlaybackState.PLAYING:
            self._status.state = PlaybackState.PAUSED
            self._last_wall_ns = None

    def resume(self) -> None:
        if self._status.state in (PlaybackState.PAUSED, PlaybackState.IDLE):
            if self._status.state is PlaybackState.IDLE:
                self._cursor = 0
                self._status.position_ns = 0
            self._status.state = PlaybackState.PLAYING
            self._last_wall_ns = now_monotonic_ns()

    def set_speed(self, speed: float) -> float:
        """设置播放速度，返回钳制后的实际值（0.25–4.0）。"""
        if speed != speed or speed <= 0:  # NaN 或非正
            raise ProtocolError(f"非法播放速度：{speed}")
        clamped = max(SPEED_MIN, min(SPEED_MAX, float(speed)))
        self._status.speed = clamped
        return clamped

    def seek(self, position_ns: int, *, clear_hud: bool = True) -> SeekResult:
        """跳到录制时间轴上的 ``position_ns``。

        默认 ``clear_hud=True``：**跳转必须清空过期 HUD 状态**，
        否则雷达上会残留上一个时刻的方向点，让观看者误以为那是当前方位。
        """
        position = max(0, min(self._status.duration_ns, int(position_ns)))
        index = bisect.bisect_left(self._offsets, position)
        if index >= len(self._offsets):
            index = len(self._offsets) - 1
        self._status.position_ns = position
        self._cursor = index
        if self._status.state is PlaybackState.FINISHED:
            self._status.state=PlaybackState.PAUSED
        self._last_wall_ns = now_monotonic_ns()
        if self._cursor >= len(self._recorded):
            self._status.state = PlaybackState.FINISHED

        cleared = bool(clear_hud)
        if clear_hud:
            self._status.cleansed_on_seek += 1
        result = SeekResult(
            requested_ns=int(position_ns),
            actual_ns=self._status.position_ns,
            index=self._cursor,
            cleared=cleared,
        )
        if self._on_seek is not None:
            self._on_seek(result)
        return result

    def seek_ratio(self, ratio: float, *, clear_hud: bool = True) -> SeekResult:
        """按比例跳转（0.0–1.0）。"""
        ratio = max(0.0, min(1.0, float(ratio)))
        return self.seek(int(self._status.duration_ns * ratio), clear_hud=clear_hud)

    # ---- 驱动 ----

    def tick(self, bus: EventBus, wall_ns: int | None = None) -> list[EventEnvelope]:
        """推进时间轴并发布到期事件。

        参数：
            bus：事件总线
            wall_ns：当前墙钟（纳秒）。默认取 ``time.monotonic_ns()``；
                测试可传入受控时钟。

        返回本次发布的事件列表。
        """
        if self._status.state is not PlaybackState.PLAYING:
            return []
        if self._session is None:
            raise ValueError("ReplayScheduler 未绑定会话")

        wall = now_monotonic_ns() if wall_ns is None else int(wall_ns)
        if self._last_wall_ns is not None:
            elapsed = max(0, wall - self._last_wall_ns)
            self._status.position_ns += int(elapsed * self._status.speed)
        self._last_wall_ns = wall

        if self._status.position_ns >= self._status.duration_ns:
            self._status.position_ns = self._status.duration_ns
            self._status.state = PlaybackState.FINISHED

        published: list[EventEnvelope] = []
        while (
            self._cursor < len(self._recorded)
            and self._offsets[self._cursor] <= self._status.position_ns
        ):
            original = self._recorded[self._cursor]
            if self._prepare_event is not None:
                original = self._prepare_event(original)
            bus.publish(self._rewrap(original))
            published.append(self._recorded[self._cursor])
            self._cursor += 1
            self._status.published += 1

        if self._cursor >= len(self._recorded):
            self._status.state = PlaybackState.FINISHED
        return published

    def _rewrap(self, original: EventEnvelope) -> EventEnvelope:
        """重新封装为回放事件：新会话/新序号/当前时钟，保留 event_id 与 origin。"""
        if self._session is None:
            raise ValueError("ReplayScheduler 未绑定会话")
        now = now_monotonic_ns()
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
            monotonic_ns=now,
            utc=self._utc,
            coordinate_frame=original.coordinate_frame,
            calibration_id=original.calibration_id,
            confidence=original.confidence,
            expires_monotonic_ns=(now + lifetime) if lifetime is not None else None,
            payload=original.payload,
            origin=original.origin,
        )
