"""DOA 数据源测试（P4/G3）：音频事件 → 方向估计 → DOA 事件。

验证的是**管线正确性与诚实性**：
- 音频帧经 BufferRegistry 送到估计线程，结果以 DOA_ESTIMATE 发布；
- 静音/缓冲区被淘汰时发 valid=False，**不猜测方向**；
- 事件有效期、坐标系、标定 ID、算法版本都正确携带；
- 头动补偿成功用 head 系，降级时用 array 系并标注未补偿。

所有音频均为合成信号，**不构成任何实测精度结论**。
"""

from __future__ import annotations

import time

import numpy as np
import pytest

from echomeet.algorithms.doa.geometry import linear_array
from echomeet.algorithms.motion.rotating_compensator import RotatingHeadMotionCompensator
from echomeet.core.errors import DeviceError
from echomeet.core.events import AudioPayload, EventEnvelope, EventType
from echomeet.core.status import SourceMode
from echomeet.core.timebase import TimeDomain, now_monotonic_ns, now_utc
from echomeet.sources.buffers import BoundedBufferRegistry
from echomeet.sources.doa_source import DOA_TTL_NS, DoaEstimatorSource
from tests.helpers import make_bus
from echomeet.algorithms.doa.synth import synth_multichannel, synth_silence

FS = 16000


@pytest.fixture()
def geometry():
    return linear_array(0.04, 4)


def publish_audio(bus, session, buffers, data: np.ndarray, mono_ns: int | None = None, seq: int = 0):
    """把一块 PCM 放进 registry 并发布 AUDIO_FRAME 事件。"""
    mono = now_monotonic_ns() if mono_ns is None else mono_ns
    buffer_id = buffers.put(data)
    bus.publish(
        EventEnvelope(
            event_id=f"audio-{seq}",
            session_id=session.session_id,
            sequence=seq,
            event_type=EventType.AUDIO_FRAME,
            source_mode=SourceMode.LIVE,
            source_id="live:test",
            monotonic_ns=mono,
            time_domain=TimeDomain.DEVICE_AUDIO,
            utc=now_utc(),
            payload=AudioPayload(
                buffer_id=buffer_id,
                channel_count=int(data.shape[1]),
                sample_rate_hz=FS,
                sample_count=int(data.shape[0]),
            ),
        )
    )
    return mono


class TestLifecycle:
    def test_start_requires_session(self, geometry):
        source = DoaEstimatorSource(geometry, FS, buffers=BoundedBufferRegistry())
        bus, _ = make_bus(SourceMode.LIVE)
        with pytest.raises(DeviceError, match="bind"):
            source.start(bus)

    def test_start_requires_buffers(self, geometry):
        source = DoaEstimatorSource(geometry, FS)
        bus, sessions = make_bus(SourceMode.LIVE)
        source.bind(sessions.active)
        with pytest.raises(DeviceError, match="BufferRegistry"):
            source.start(bus)

    def test_stop_is_idempotent(self, geometry):
        source = DoaEstimatorSource(geometry, FS, buffers=BoundedBufferRegistry())
        source.stop()  # 未启动也应安全


class TestPipeline:
    def test_audio_frame_produces_doa_event(self, geometry):
        bus, sessions = make_bus(SourceMode.LIVE)
        buffers = BoundedBufferRegistry()
        received = []
        bus.subscribe(received.append)
        source = DoaEstimatorSource(geometry, FS, buffers=buffers)
        source.bind(sessions.active)
        source.start(bus)
        try:
            publish_audio(bus, sessions.active, buffers, synth_multichannel(geometry, 30, FS, seconds=0.4))
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and not any(
                e.event_type is EventType.DOA_ESTIMATE for e in received
            ):
                time.sleep(0.02)
        finally:
            source.stop()

        doa = [e for e in received if e.event_type is EventType.DOA_ESTIMATE]
        assert len(doa) == 1
        event = doa[0]
        assert event.payload.valid is True
        assert event.payload.algorithm == "gcc-phat/0.1"
        assert event.coordinate_frame == "array"
        assert event.calibration_id == "sim-calib-linear"
        assert event.source_mode is SourceMode.LIVE
        assert source.stats.estimates_valid == 1

    def test_doa_event_has_ttl(self, geometry):
        bus, sessions = make_bus(SourceMode.LIVE)
        buffers = BoundedBufferRegistry()
        received = []
        bus.subscribe(received.append)
        source = DoaEstimatorSource(geometry, FS, buffers=buffers)
        source.bind(sessions.active)
        source.start(bus)
        try:
            publish_audio(bus, sessions.active, buffers, synth_multichannel(geometry, 20, FS, seconds=0.4))
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and not received:
                time.sleep(0.02)
        finally:
            source.stop()
        doa = [e for e in received if e.event_type is EventType.DOA_ESTIMATE]
        assert doa
        # TTL 是相对"发布时刻"计的；这里校验量级正确
        assert doa[0].expires_monotonic_ns - doa[0].monotonic_ns >= DOA_TTL_NS - 5_000_000

    def test_estimate_is_accurate_on_synthetic_signal(self, geometry):
        bus, sessions = make_bus(SourceMode.LIVE)
        buffers = BoundedBufferRegistry()
        received = []
        bus.subscribe(received.append)
        source = DoaEstimatorSource(geometry, FS, buffers=buffers)
        source.bind(sessions.active)
        source.start(bus)
        try:
            publish_audio(bus, sessions.active, buffers, synth_multichannel(geometry, 25, FS, seconds=0.4, seed=88))
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and not any(
                e.event_type is EventType.DOA_ESTIMATE for e in received
            ):
                time.sleep(0.02)
        finally:
            source.stop()
        doa = [e for e in received if e.event_type is EventType.DOA_ESTIMATE]
        assert doa
        assert abs(doa[0].payload.azimuth_deg - 25.0) < 3.0


class TestUnknownPaths:
    def test_silence_yields_invalid_event(self, geometry):
        bus, sessions = make_bus(SourceMode.LIVE)
        buffers = BoundedBufferRegistry()
        received = []
        bus.subscribe(received.append)
        source = DoaEstimatorSource(geometry, FS, buffers=buffers)
        source.bind(sessions.active)
        source.start(bus)
        try:
            publish_audio(bus, sessions.active, buffers, synth_silence(geometry, FS, 0.3))
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and not any(
                e.event_type is EventType.DOA_ESTIMATE for e in received
            ):
                time.sleep(0.02)
        finally:
            source.stop()
        doa = [e for e in received if e.event_type is EventType.DOA_ESTIMATE]
        assert doa
        assert doa[0].payload.valid is False, "静音时不得声称有效方向"
        assert source.stats.estimates_unknown == 1

    def test_evicted_buffer_is_dropped_not_guessed(self, geometry):
        """缓冲区被淘汰时如实丢弃并计数，不猜测数据。"""
        bus, sessions = make_bus(SourceMode.LIVE)
        buffers = BoundedBufferRegistry(max_bytes=100)  # 极小上界，强制淘汰
        source = DoaEstimatorSource(geometry, FS, buffers=buffers)
        source.bind(sessions.active)
        source.start(bus)
        try:
            data = synth_multichannel(geometry, 10, FS, seconds=0.3)
            mono = now_monotonic_ns()
            buffer_id = buffers.put(data)
            buffers.put(np.zeros(10000, dtype=np.int16))  # 触发淘汰
            bus.publish(
                EventEnvelope(
                    event_id="a-evicted",
                    session_id=sessions.active.session_id,
                    sequence=0,
                    event_type=EventType.AUDIO_FRAME,
                    source_mode=SourceMode.LIVE,
                    source_id="live:test",
                    monotonic_ns=mono,
                    time_domain=TimeDomain.DEVICE_AUDIO,
                    utc=now_utc(),
                    payload=AudioPayload(
                        buffer_id=buffer_id,
                        channel_count=4,
                        sample_rate_hz=FS,
                        sample_count=data.shape[0],
                    ),
                )
            )
            time.sleep(0.2)
        finally:
            source.stop()
        assert source.stats.frames_dropped >= 1
        assert source.stats.published == 0

    def test_non_audio_events_ignored(self, geometry):
        bus, sessions = make_bus(SourceMode.LIVE)
        buffers = BoundedBufferRegistry()
        source = DoaEstimatorSource(geometry, FS, buffers=buffers)
        source.bind(sessions.active)
        source.start(bus)
        try:
            from echomeet.core.events import ImuPayload

            bus.publish(
                EventEnvelope(
                    event_id="imu-1",
                    session_id=sessions.active.session_id,
                    sequence=0,
                    event_type=EventType.IMU_POSE,
                    source_mode=SourceMode.LIVE,
                    source_id="live:imu",
                    monotonic_ns=now_monotonic_ns(),
                    time_domain=TimeDomain.DEVICE_IMU,
                    utc=now_utc(),
                    payload=ImuPayload(roll_deg=0.0, pitch_deg=0.0, yaw_deg=10.0),
                )
            )
            time.sleep(0.15)
        finally:
            source.stop()
        assert source.stats.frames_received == 0


class TestCompensationIntegration:
    def test_compensated_event_uses_world_relative_frame(self, geometry):
        bus, sessions = make_bus(SourceMode.LIVE)
        buffers = BoundedBufferRegistry()
        received = []
        bus.subscribe(received.append)
        comp = RotatingHeadMotionCompensator()
        source = DoaEstimatorSource(geometry, FS, buffers=buffers, compensator=comp)
        source.bind(sessions.active)
        source.start(bus)
        try:
            mono = now_monotonic_ns()
            comp.update_pose(0.0, 0.0, 20.0, mono)  # 头左转 20°
            publish_audio(bus, sessions.active, buffers, synth_multichannel(geometry, 10, FS, seconds=0.4, seed=5), mono_ns=mono)
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and not any(
                e.event_type is EventType.DOA_ESTIMATE for e in received
            ):
                time.sleep(0.02)
        finally:
            source.stop()

        doa = [e for e in received if e.event_type is EventType.DOA_ESTIMATE]
        assert doa
        assert doa[0].coordinate_frame == "world_relative"
        pair = source.last_compensation
        assert pair.compensated is True
        assert pair.azimuth_head_deg == pytest.approx(pair.azimuth_array_deg + 20.0, abs=0.5)

    def test_stale_pose_degrades_to_array_frame(self, geometry):
        bus, sessions = make_bus(SourceMode.LIVE)
        buffers = BoundedBufferRegistry()
        received = []
        bus.subscribe(received.append)
        comp = RotatingHeadMotionCompensator(max_pose_age_ns=10_000_000)  # 10 ms
        source = DoaEstimatorSource(geometry, FS, buffers=buffers, compensator=comp)
        source.bind(sessions.active)
        source.start(bus)
        try:
            mono = now_monotonic_ns()
            comp.update_pose(0.0, 0.0, 20.0, mono - 500_000_000)  # 姿态已过期 500 ms
            publish_audio(bus, sessions.active, buffers, synth_multichannel(geometry, 10, FS, seconds=0.4, seed=6), mono_ns=mono)
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and not any(
                e.event_type is EventType.DOA_ESTIMATE for e in received
            ):
                time.sleep(0.02)
        finally:
            source.stop()

        doa = [e for e in received if e.event_type is EventType.DOA_ESTIMATE]
        assert doa
        assert doa[0].coordinate_frame == "array", "降级时必须标注为未补偿"
        assert source.last_compensation.compensated is False
        assert comp.diagnostics.degradations_stale_pose >= 1

    def test_no_compensator_keeps_array_frame(self, geometry):
        bus, sessions = make_bus(SourceMode.LIVE)
        buffers = BoundedBufferRegistry()
        received = []
        bus.subscribe(received.append)
        source = DoaEstimatorSource(geometry, FS, buffers=buffers)
        source.bind(sessions.active)
        source.start(bus)
        try:
            publish_audio(bus, sessions.active, buffers, synth_multichannel(geometry, 5, FS, seconds=0.4, seed=7))
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and not any(
                e.event_type is EventType.DOA_ESTIMATE for e in received
            ):
                time.sleep(0.02)
        finally:
            source.stop()
        doa = [e for e in received if e.event_type is EventType.DOA_ESTIMATE]
        assert doa[0].coordinate_frame == "array"


class TestHonesty:
    def test_event_carries_sim_calibration_id(self, geometry):
        bus, sessions = make_bus(SourceMode.LIVE)
        buffers = BoundedBufferRegistry()
        received = []
        bus.subscribe(received.append)
        source = DoaEstimatorSource(geometry, FS, buffers=buffers)
        source.bind(sessions.active)
        source.start(bus)
        try:
            publish_audio(bus, sessions.active, buffers, synth_multichannel(geometry, 0, FS, seconds=0.4, seed=8))
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and not any(
                e.event_type is EventType.DOA_ESTIMATE for e in received
            ):
                time.sleep(0.02)
        finally:
            source.stop()
        doa = [e for e in received if e.event_type is EventType.DOA_ESTIMATE]
        assert doa
        assert doa[0].calibration_id.startswith("sim-"), (
            "合成几何的标定 ID 必须带 sim- 前缀，防止被当作实测标定"
        )

    def test_stats_summary_is_descriptive(self, geometry):
        source = DoaEstimatorSource(geometry, FS, buffers=BoundedBufferRegistry())
        text = source.stats.describe()
        assert "音频帧" in text
        assert "DOA 事件" in text
