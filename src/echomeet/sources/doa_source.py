"""DOA 估计数据源（P4/G3）：把算法结果接入统一事件流。

职责边界：
- **吃**：``AUDIO_FRAME`` 事件（从 BufferRegistry 取样本）；
- **算**：调用 :class:`~echomeet.algorithms.doa.estimator.GccPhatDoaEstimator`；
- **发**：``DOA_ESTIMATE`` 事件 + 可选的 ``IMU_POSE`` 驱动的头动补偿。

设计要求（源自 docs/01 与 docs/02）：
- 估计在**工作线程**里跑，UI 只订阅事件（不在 UI 线程做 FFT）；
- 无法定向时发布 ``valid=False`` 事件（下游显示"未知"），
  ``azimuth_deg`` 填 0.0 仅作占位，**下游必须看 valid**；
- 算法版本写进 payload，任何结果都可追溯；
- 补偿前后结果都保留：payload 里是补偿后的方位角，
  ``origin``/diagnostics 里保留补偿前值供对照评测。

诚实性：本模块的输出**不包含**任何实测精度宣称；
``algorithm`` 字段会带 ``sim-calib`` 几何标记。
"""

from __future__ import annotations

import queue
import threading
from dataclasses import dataclass, field

import numpy as np

from echomeet.algorithms.doa.base import DoaResult
from echomeet.algorithms.doa.estimator import ALGORITHM_VERSION, GccPhatDoaEstimator
from echomeet.algorithms.doa.geometry import ArrayGeometry
from echomeet.algorithms.motion.rotating_compensator import RotatingHeadMotionCompensator
from echomeet.core.errors import DeviceError
from echomeet.core.events import (
    AudioPayload,
    DeviceStatusPayload,
    DoaPayload,
    EventEnvelope,
    EventType,
    ImuPayload,
    CoordinateFrame,
)
from echomeet.core.session import Session
from echomeet.core.status import DeviceState, SourceMode
from echomeet.core.timebase import TimeDomain, now_monotonic_ns, now_utc
from echomeet.sources.base import DataSource
from echomeet.sources.buffers import BufferRegistry
from echomeet.sources.bus import EventBus

#: DOA 事件有效期（300 ms；过期后 HUD 必须淡出而不是停在旧方向）
DOA_TTL_NS = 300_000_000


@dataclass
class DoaSourceStats:
    """DOA 数据源统计。"""

    frames_received: int = 0
    frames_dropped: int = 0
    estimates_valid: int = 0
    estimates_unknown: int = 0
    published: int = 0
    publish_errors: int = 0
    last_reason: str = ""

    def describe(self) -> str:
        text = (
            f"收到音频帧 {self.frames_received}，丢弃 {self.frames_dropped}；"
            f"有效方向 {self.estimates_valid}，未知 {self.estimates_unknown}；"
            f"发布 {self.published} 条 DOA 事件"
        )
        if self.frames_dropped and self.frames_received == self.frames_dropped:
            text += (
                "。注意：所有音频帧的 buffer 都不在注册表中（模拟场景只带占位 "
                "buffer_id，不含真实 PCM）—— 方向估计需要真实的实时音频源。"
            )
        if self.last_reason:
            text += f"；最后原因：{self.last_reason}"
        return text


@dataclass
class CompensationPair:
    """一次补偿的前后对照（供实验记录与评测）。"""

    azimuth_array_deg: float | None
    azimuth_head_deg: float | None
    compensated: bool
    imu_age_ns: int | None


class DoaEstimatorSource(DataSource):
    """把多通道音频流变成方向估计事件的数据源。

    **来源模式**：本源是"派生源"（由音频帧计算得出），其事件必须与
    **当前会话模式**一致 —— 总线会校验 source_mode 与会话模式匹配。
    因此 `mode` 在 ``start()`` 时按会话模式设置，而不是写死 LIVE。
    """

    def __init__(
        self,
        geometry: ArrayGeometry,
        sample_rate_hz: int = 16000,
        source_id: str = "doa:gcc-phat",
        frame_samples: int = 1024,
        compensator: RotatingHeadMotionCompensator | None = None,
        buffers: BufferRegistry | None = None,
        queue_maxsize: int = 64,
        raw_channels: tuple[int, ...] | None = None,
        hop_ratio: float = .5,
        vad_dbfs: float = -50,
        min_reliability: float = .05,
    ) -> None:
        super().__init__(source_id)
        self.mode = SourceMode.LIVE  # 未绑定会话前的默认值；start() 会按会话模式覆盖
        self._geometry = geometry
        self._sample_rate_hz = sample_rate_hz
        self._buffers = buffers
        self._compensator = compensator
        self._raw_channels = raw_channels
        self._estimator = GccPhatDoaEstimator(frame_samples=frame_samples,
            hop_ratio=hop_ratio, vad_threshold_dbfs=vad_dbfs, min_pair_reliability=min_reliability)
        self._estimator.configure(geometry, sample_rate_hz)
        self._queue: queue.Queue[tuple[np.ndarray, int]] = queue.Queue(maxsize=queue_maxsize)
        self._stop_event = threading.Event()
        self._worker: threading.Thread | None = None
        self._stats = DoaSourceStats()
        self._lock = threading.Lock()
        self._last_pair: CompensationPair | None = None
        self._unsubscribers: list = []
        self._bus: EventBus | None = None

    # ---- 属性 ----

    @property
    def stats(self) -> DoaSourceStats:
        return self._stats

    @property
    def estimator(self) -> GccPhatDoaEstimator:
        return self._estimator

    @property
    def compensator(self) -> RotatingHeadMotionCompensator | None:
        return self._compensator

    @property
    def last_compensation(self) -> CompensationPair | None:
        return self._last_pair

    def attach_buffers(self, buffers: BufferRegistry) -> None:
        """绑定 BufferRegistry（音频样本本体从这里取）。"""
        self._buffers = buffers

    # ---- 生命周期 ----

    def start(self, bus: EventBus) -> None:
        """订阅 AUDIO_FRAME 并启动估计工作线程。"""
        if self._session is None:
            raise DeviceError("DoaEstimatorSource.start 前必须 bind(session)")
        if self._buffers is None:
            raise DeviceError(
                "DoaEstimatorSource 未绑定 BufferRegistry，无法取回音频样本"
            )
        self._stop_event.clear()
        self._bus = bus
        # 派生源的事件必须与会话模式一致，否则总线会拒绝（SourceModeError）
        self.mode = self._session.mode
        # 订阅音频帧
        self._unsubscribers.append(bus.subscribe(self._on_event))
        self._worker = threading.Thread(
            target=self._estimate_loop, name="echomeet-doa-worker", daemon=True
        )
        self._worker.start()
        self._publish_status(
            bus,
            DeviceState.STREAMING,
            f"DOA 估计已启动（{ALGORITHM_VERSION}，几何 {self._geometry.calibration_id}）",
        )

    def stop(self) -> None:
        self._stop_event.set()
        for unsubscribe in self._unsubscribers:
            try:
                unsubscribe()
            except Exception:  # noqa: BLE001
                pass
        self._unsubscribers.clear()
        if self._worker is not None:
            self._worker.join(timeout=2.0)
            self._worker = None
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break

    # ---- 事件接入 ----

    def _on_event(self, envelope: EventEnvelope) -> None:
        """总线回调：只入队，不在此处计算（避免阻塞发布方）。"""
        if envelope.event_type is EventType.IMU_POSE and self._compensator is not None:
            pose = envelope.payload
            if isinstance(pose, ImuPayload) and all(v is not None for v in (pose.roll_deg,pose.pitch_deg,pose.yaw_deg)):
                with self._lock:
                    self._compensator.update_pose(pose.roll_deg,pose.pitch_deg,pose.yaw_deg,envelope.monotonic_ns)
            return
        if envelope.event_type is not EventType.AUDIO_FRAME:
            return
        payload = envelope.payload
        if not isinstance(payload, AudioPayload):
            return
        self._stats.frames_received += 1
        if self._buffers is None:
            self._stats.frames_dropped += 1
            return
        try:
            samples = self._buffers.get(payload.buffer_id)
        except KeyError:
            # buffer 已被淘汰：如实丢弃并计数，不猜测数据
            self._stats.frames_dropped += 1
            return
        samples = np.asarray(samples)
        if samples.ndim == 2 and self._raw_channels is not None:
            indices = [i-1 for i in self._raw_channels]
            if len(indices) != self._geometry.mic_count or max(indices) >= samples.shape[1]:
                self._stats.frames_dropped += 1
                self._stats.last_reason = "原始通道映射与采集通道或几何不匹配"
                return
            samples = samples[:, indices]
        if payload.sample_rate_hz != self._sample_rate_hz:
            self._stats.frames_dropped += 1
            self._stats.last_reason = "音频采样率与定位配置不一致，请重启估计"
            return
        try:
            self._queue.put_nowait((np.asarray(samples), envelope.monotonic_ns))
        except queue.Full:
            try:
                self._queue.get_nowait()
                self._stats.frames_dropped += 1
                self._queue.put_nowait((np.asarray(samples), envelope.monotonic_ns))
            except queue.Empty:  # pragma: no cover
                self._stats.frames_dropped += 1

    # ---- 估计线程 ----

    def _estimate_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                samples, mono_ns = self._queue.get(timeout=0.1)
            except queue.Empty:
                continue
            try:
                result = self._estimator.estimate(samples, mono_ns)
                self._handle_result(result, mono_ns)
            except Exception as exc:  # noqa: BLE001 - 单帧失败不阻断整体
                self._stats.last_reason = f"估计异常：{exc}"

    def _handle_result(self, result: DoaResult, mono_ns: int) -> None:
        if result.valid and result.azimuth_deg is not None:
            self._stats.estimates_valid += 1
        else:
            self._stats.estimates_unknown += 1
            self._stats.last_reason = (
                self._estimator.diagnostics.describe()
            )
        pair = self._compensate(result, mono_ns)
        self._last_pair = pair
        self._emit(result, pair, mono_ns)

    def _compensate(self, result: DoaResult, mono_ns: int) -> CompensationPair:
        """若配置了补偿器且结果有效，做头动补偿（含降级路径）。"""
        if result.azimuth_deg is None:
            return CompensationPair(None, None, False, None)
        if self._compensator is None:
            return CompensationPair(result.azimuth_deg, None, False, None)
        with self._lock:
            comp = self._compensator.compensate(result.azimuth_deg, mono_ns)
        return CompensationPair(
            azimuth_array_deg=comp.azimuth_array_deg,
            azimuth_head_deg=comp.azimuth_head_deg,
            compensated=comp.compensated,
            imu_age_ns=comp.imu_age_ns,
        )

    def _emit(self, result: DoaResult, pair: CompensationPair, mono_ns: int) -> None:
        """把结果发布成 DOA_ESTIMATE 事件。"""
        bus = self._bus
        if bus is None or self._session is None:
            return
        # 补偿成功时用 head 系角度；降级时发出 array 角度且标注未补偿。
        if pair.compensated and pair.azimuth_head_deg is not None:
            azimuth = pair.azimuth_head_deg
            frame = "world_relative"
        else:
            azimuth = result.azimuth_deg if result.azimuth_deg is not None else 0.0
            frame = "array"

        payload = DoaPayload(
            azimuth_deg=azimuth,
            valid=result.valid,
            algorithm=result.algorithm,
            reliability=result.reliability,
            azimuth_array_deg=pair.azimuth_array_deg,
            compensated=pair.compensated,
            imu_age_ns=pair.imu_age_ns,
        )
        sequence = self.next_sequence()
        captured = now_monotonic_ns()
        envelope = EventEnvelope(
            event_id=f"{self._source_id}-{sequence}",
            session_id=self._session.session_id,
            sequence=sequence,
            event_type=EventType.DOA_ESTIMATE,
            source_mode=self.mode,
            source_id=self._source_id,
            monotonic_ns=mono_ns,
            time_domain=TimeDomain.HOST_MONOTONIC,
            utc=now_utc(),
            coordinate_frame=CoordinateFrame(frame),
            calibration_id=self._geometry.calibration_id,
            confidence=result.reliability,
            expires_monotonic_ns=mono_ns + DOA_TTL_NS,
            payload=payload,
        )
        try:
            bus.publish(envelope)
            self._stats.published += 1
        except Exception:  # noqa: BLE001
            self._stats.publish_errors += 1

    @property
    def _bus_ref(self) -> EventBus | None:
        return self._bus

    def _publish_status(self, bus: EventBus, state: DeviceState, detail: str) -> None:
        if self._session is None:
            return
        try:
            sequence = self.next_sequence()
            bus.publish(
                EventEnvelope(
                    event_id=f"{self._source_id}-status-{sequence}",
                    session_id=self._session.session_id,
                    sequence=sequence,
                    event_type=EventType.DEVICE_STATUS,
                    source_mode=self.mode,
                    source_id=self._source_id,
                    monotonic_ns=now_monotonic_ns(),
                    utc=now_utc(),
                    payload=DeviceStatusPayload(
                        kind="doa", state=state.value, detail=detail
                    ),
                )
            )
        except Exception:  # noqa: BLE001
            pass
