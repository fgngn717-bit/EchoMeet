"""IMU 实时采集数据源（P3）。

把 :class:`~echomeet.devices.imu.serial_reader.Wt901cImuStream` 的阻塞读取
放到工作线程，按 ``IMU_POSE`` 事件发布到 EventBus。

线程与背压（docs/04 §8）：
- 串口读取在工作线程中进行，Qt 主线程只接收事件；
- 内部使用有界队列：队列满时**丢弃最旧样本并计数**（UI 显示用），
  但``dropped`` 计数必须可通过 ``stats()`` 观测，不静默丢弃；
- 断线（读取异常）会发布 ``DEVICE_STATUS`` 并停止出流，不会把 live 悄悄
  改成 simulated。
"""

from __future__ import annotations

import queue
import threading
from dataclasses import dataclass

from echomeet.core.errors import DeviceError
from echomeet.core.events import CoordinateFrame, DeviceStatusPayload, EventEnvelope, EventType, ImuPayload
from echomeet.core.session import Session
from echomeet.core.settings import ImuSettings
from echomeet.core.status import DeviceState, SourceMode
from echomeet.core.timebase import TimeDomain, now_monotonic_ns, now_utc
from echomeet.devices.imu.serial_reader import ImuReadResult, Wt901cImuStream
from echomeet.sources.base import DataSource
from echomeet.sources.bus import EventBus

#: 姿态事件有效期（1s）：超过即视为过期，HUD 不得沿用旧姿态
IMU_TTL_NS = 1_000_000_000


@dataclass
class SourceStats:
    """实时源统计（可观测的背压/健康度）。"""

    published: int = 0
    dropped: int = 0
    publish_errors: int = 0

    def describe(self) -> str:
        return (
            f"已发布 {self.published} 条姿态事件，丢弃 {self.dropped} 条（队列满），"
            f"发布失败 {self.publish_errors} 次"
        )


class ImuLiveSource(DataSource):
    """WT901C-TTL 实时姿态数据源。"""

    mode = SourceMode.LIVE

    def __init__(
        self,
        settings: ImuSettings,
        stream: Wt901cImuStream | None = None,
        source_id: str = "live:wt901c",
        queue_maxsize: int = 256,
        read_timeout_s: float = 0.2,
    ) -> None:
        super().__init__(source_id)
        self._settings = settings
        self._stream = stream or Wt901cImuStream()
        self._queue: queue.Queue[ImuReadResult] = queue.Queue(maxsize=queue_maxsize)
        self._stop_event = threading.Event()
        self._reader: threading.Thread | None = None
        self._stats = SourceStats()
        self._read_timeout_s = read_timeout_s
        self._error: str = ""

    # ---- 生命周期 ----

    def open(self) -> None:
        """打开串口（失败显式报错，不静默降级）。"""
        self._stream.open(self._settings)

    def start(self, bus: EventBus) -> None:
        """开始采集。必须先 bind(session)。

        无论流是否已标记打开都调用一次 ``open``：串口可能因拔插/占用而失效，
        "以为已打开"会造成静默无数据，比显式报错更糟。
        """
        if self._session is None:
            raise DeviceError("ImuLiveSource.start 前必须 bind(session)")
        try:
            self.open()
        except DeviceError as exc:
            self._publish_status(bus, DeviceState.ERROR, str(exc))
            raise

        self._stop_event.clear()
        self._error = ""
        self._publish_status(bus, DeviceState.STREAMING, "WT901C-TTL 姿态流开始（live）")
        self._reader = threading.Thread(
            target=self._read_loop, name="echomeet-imu-reader", daemon=True
        )
        self._reader.start()

    def stop(self) -> None:
        """停止采集并安全释放串口。"""
        self._stop_event.set()
        if self._reader is not None:
            self._reader.join(timeout=2.0)
            self._reader = None
        try:
            self._stream.close()
        except Exception:  # noqa: BLE001 - 关闭失败不应阻断退出
            pass
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break

    @property
    def stats(self) -> SourceStats:
        return self._stats

    @property
    def stream(self) -> Wt901cImuStream:
        return self._stream

    @property
    def last_error(self) -> str:
        return self._error

    # ---- 内部 ----

    def _read_loop(self) -> None:
        """工作线程：阻塞读取并填充队列（队列满时丢最旧并计数）。"""
        stream = self._stream
        while not self._stop_event.is_set():
            try:
                result = stream.read_result(self._read_timeout_s)
            except Exception as exc:  # 断线/读取异常
                self._error = str(exc)
                self._stop_event.set()
                break
            if result is None:
                continue
            try:
                self._queue.put_nowait(result)
            except queue.Full:
                try:
                    self._queue.get_nowait()
                    self._stats.dropped += 1
                    self._queue.put_nowait(result)
                except queue.Empty:  # pragma: no cover - 竞态兜底
                    self._stats.dropped += 1

    def publish_pending(self, bus: EventBus) -> int:
        """把队列中已采集的样本发布为事件，返回发布数量。

        由 UI 定时器或测试驱动调用；这样发布发生在调用方线程，
        避免跨线程直接写总线带来的不确定性。
        """
        if self._session is None:
            raise DeviceError("ImuLiveSource 未绑定会话，不能发布")
        count = 0
        while True:
            try:
                result = self._queue.get_nowait()
            except queue.Empty:
                break
            if self._session is None:  # pragma: no cover - 会话中途结束
                break
            envelope = self._build_envelope(result, self._session)
            try:
                bus.publish(envelope)
                self._stats.published += 1
                count += 1
            except Exception:  # noqa: BLE001 - 单条失败不影响后续
                self._stats.publish_errors += 1
        if self._error and self._stop_event.is_set():
            self._publish_status(bus, DeviceState.DISCONNECTED, f"IMU 读取出错：{self._error}")
            self._error = ""
        return count

    def _build_envelope(self, result: ImuReadResult, session: Session) -> EventEnvelope:
        sample = result.sample
        captured = result.host_monotonic_ns or now_monotonic_ns()
        sequence = self.next_sequence()
        return EventEnvelope(
            event_id=f"{self._source_id}-{sequence}",
            session_id=session.session_id,
            sequence=sequence,
            event_type=EventType.IMU_POSE,
            source_mode=self.mode,
            source_id=self._source_id,
            monotonic_ns=captured,
            time_domain=TimeDomain.DEVICE_IMU,
            utc=now_utc(),
            coordinate_frame=CoordinateFrame.HEAD,
            calibration_id=None,
            confidence=None,
            expires_monotonic_ns=captured + IMU_TTL_NS,
            payload=ImuPayload(
                roll_deg=sample.roll_deg,
                pitch_deg=sample.pitch_deg,
                yaw_deg=sample.yaw_deg,
                gyro_dps=sample.gyro_dps,
            ),
        )

    def _publish_status(self, bus: EventBus, state: DeviceState, detail: str) -> None:
        if self._session is None:
            return
        try:
            seq = self.next_sequence()
            bus.publish(
                EventEnvelope(
                    event_id=f"{self._source_id}-status-{seq}",
                    session_id=self._session.session_id,
                    sequence=seq,
                    event_type=EventType.DEVICE_STATUS,
                    source_mode=self.mode,
                    source_id=self._source_id,
                    monotonic_ns=now_monotonic_ns(),
                    utc=now_utc(),
                    coordinate_frame=CoordinateFrame.HEAD,
                    payload=DeviceStatusPayload(
                        kind="imu", state=state.value, detail=detail
                    ),
                )
            )
        except Exception:  # noqa: BLE001 - 状态发布失败不阻断采集
            pass
