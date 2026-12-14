"""真实采集源测试（P2/P3）。

这些测试用**替身（fake）**设备驱动数据源，不访问任何真实硬件；
目的是验证：
- 采集在工作线程、发布在调用方线程（不阻塞 UI）；
- 队列满时丢弃计数可观测（不静默丢数据）；
- 断线会发布 DEVICE_STATUS 且不会悄悄把 live 变成 simulated；
- 通道数不足时显式报错（绝不用复制通道冒充多麦）。

**这些测试不构成任何实机验收。**
"""

from __future__ import annotations

import threading
import time

import numpy as np
import pytest

from echomeet.core.errors import DeviceError
from echomeet.core.events import EventType
from echomeet.core.settings import AudioSettings, ImuSettings
from echomeet.core.status import DeviceState, SourceMode
from echomeet.devices.imu.stream import ImuSample
from echomeet.sources.audio_live import AUDIO_TTL_NS, AudioLiveSource
from echomeet.sources.buffers import BoundedBufferRegistry
from echomeet.sources.imu_live import IMU_TTL_NS, ImuLiveSource
from tests.helpers import make_bus


class FakeImuStream:
    """替身 IMU 流：按预设序列返回样本，可模拟断线。"""

    def __init__(self, yaws: list[float], fail_after: int | None = None) -> None:
        self._yaws = yaws
        self._index = 0
        self._fail_after = fail_after
        self._calls = 0
        self._open = True
        self.closed = False

    @property
    def is_open(self) -> bool:
        return self._open

    def open(self, settings: ImuSettings) -> None:
        self._open = True

    def read_result(self, timeout_s: float):
        from echomeet.devices.imu.serial_reader import ImuReadResult

        self._calls += 1
        if self._fail_after is not None and self._calls > self._fail_after:
            raise DeviceError("模拟断线：串口读取异常")
        if self._index >= len(self._yaws):
            time.sleep(0.005)
            return None
        yaw = self._yaws[self._index]
        self._index += 1
        return ImuReadResult(
            sample=ImuSample(roll_deg=0.0, pitch_deg=0.0, yaw_deg=yaw),
            host_monotonic_ns=time.monotonic_ns(),
            device_yaw_deg=yaw,
            head_yaw_deg=yaw,
        )

    def close(self) -> None:
        self._open = False
        self.closed = True


class TestImuLiveSource:
    def test_start_requires_bound_session(self):
        source = ImuLiveSource(ImuSettings(port="COM_TEST"), stream=FakeImuStream([]))
        bus, _ = make_bus(SourceMode.LIVE)
        with pytest.raises(DeviceError, match="bind"):
            source.start(bus)

    def test_events_published_with_live_mode_and_ttl(self):
        bus, sessions = make_bus(SourceMode.LIVE)
        stream = FakeImuStream([10.0, 20.0, 30.0])
        source = ImuLiveSource(ImuSettings(port="COM_TEST"), stream=stream)
        source.bind(sessions.active)
        source.start(bus)
        time.sleep(0.1)
        published = source.publish_pending(bus)
        source.stop()

        assert published == 3
        assert source.stats.published == 3
        assert stream.closed is True

    def test_collected_events_carry_live_source_mode(self):
        bus, sessions = make_bus(SourceMode.LIVE)
        received = []
        bus.subscribe(received.append)
        stream = FakeImuStream([5.0])
        source = ImuLiveSource(ImuSettings(port="COM_TEST"), stream=stream)
        source.bind(sessions.active)
        source.start(bus)
        time.sleep(0.08)
        source.publish_pending(bus)
        source.stop()

        imu = [e for e in received if e.event_type is EventType.IMU_POSE]
        assert imu
        assert imu[0].source_mode is SourceMode.LIVE
        assert imu[0].expires_monotonic_ns == imu[0].monotonic_ns + IMU_TTL_NS

    def test_disconnect_publishes_device_status_and_stops(self):
        bus, sessions = make_bus(SourceMode.LIVE)
        received = []
        bus.subscribe(received.append)
        stream = FakeImuStream([1.0, 2.0, 3.0, 4.0], fail_after=2)
        source = ImuLiveSource(ImuSettings(port="COM_TEST"), stream=stream)
        source.bind(sessions.active)
        source.start(bus)
        time.sleep(0.15)
        source.publish_pending(bus)
        time.sleep(0.05)
        source.publish_pending(bus)
        source.stop()

        states = [
            e.payload.state
            for e in received
            if e.event_type is EventType.DEVICE_STATUS
        ]
        assert DeviceState.STREAMING.value in states
        assert DeviceState.DISCONNECTED.value in states
        # 断线不会被悄悄改成 simulated
        assert all(e.source_mode is SourceMode.LIVE for e in received)

    def test_queue_overflow_increments_dropped_counter(self):
        """队列容量极小时必须丢最旧并计数，不能静默丢弃。"""
        bus, sessions = make_bus(SourceMode.LIVE)
        stream = FakeImuStream([float(i) for i in range(200)])
        source = ImuLiveSource(
            ImuSettings(port="COM_TEST"), stream=stream, queue_maxsize=4
        )
        source.bind(sessions.active)
        source.start(bus)
        time.sleep(0.2)
        stats = source.stats
        source.stop()
        # 采集线程明显读入了超过队列容量的样本，因此必有丢弃产生
        assert stats.dropped > 0
        assert "丢弃" in stats.describe()

    def test_start_fails_when_open_raises(self):
        class FailingStream(FakeImuStream):
            def open(self, settings):
                raise DeviceError("串口不存在")

        bus, sessions = make_bus(SourceMode.LIVE)
        source = ImuLiveSource(ImuSettings(port="NOPE"), stream=FailingStream([]))
        source.bind(sessions.active)
        with pytest.raises(DeviceError, match="串口不存在"):
            source.start(bus)


class TestAudioLiveSource:
    def test_open_rejects_insufficient_channels(self, monkeypatch):
        """设备通道数不足时必须报错，禁止复制通道冒充多麦。"""
        from echomeet.devices.audio import probe as probe_module

        class FakeInfo:
            def __init__(self, name, channels):
                self.index = 0
                self.name = name
                self.device_id = "fake"
                self.host_api = "Fake"
                self.max_input_channels = channels
                self.default_samplerate = 16000
                self.capabilities = {}

        monkeypatch.setattr(
            probe_module,
            "enumerate_audio_inputs",
            lambda: [FakeInfo("ReSpeaker XVF3800", 2)],
        )
        source = AudioLiveSource(AudioSettings(channels=4))
        with pytest.raises(DeviceError, match="最多支持 2 路"):
            source.open()

    def test_open_rejects_when_no_input_devices(self, monkeypatch):
        from echomeet.devices.audio import probe as probe_module

        monkeypatch.setattr(probe_module, "enumerate_audio_inputs", lambda: [])
        source = AudioLiveSource(AudioSettings(channels=6))
        with pytest.raises(DeviceError, match="未枚举到"):
            source.open()

    def test_audio_events_carry_buffer_id_and_ttl(self):
        bus, sessions = make_bus(SourceMode.LIVE)
        received = []
        bus.subscribe(received.append)
        source = AudioLiveSource(AudioSettings(channels=4))
        source.bind(sessions.active)
        # 绕过真实设备：直接塞入一块 PCM 到队列
        data = np.zeros((1024, 4), dtype=np.int16)
        source._queue.put_nowait(data)  # noqa: SLF001 - 测试替身注入
        source.publish_pending(bus)

        audio = [e for e in received if e.event_type is EventType.AUDIO_FRAME]
        assert len(audio) == 1
        payload = audio[0].payload
        assert payload.channel_count == 4
        assert payload.sample_count == 1024
        assert payload.buffer_id.startswith("buf-")
        assert audio[0].expires_monotonic_ns == audio[0].monotonic_ns + AUDIO_TTL_NS

    def test_publish_requires_bound_session(self):
        bus, _ = make_bus(SourceMode.LIVE)
        source = AudioLiveSource(AudioSettings(channels=4))
        with pytest.raises(DeviceError, match="未绑定"):
            source.publish_pending(bus)


class TestBoundedBufferRegistry:
    def test_evicts_oldest_when_over_budget(self):
        registry = BoundedBufferRegistry(max_bytes=1000)
        ids = [registry.put(np.zeros(400, dtype=np.float32)) for _ in range(4)]
        stats = registry.stats()
        assert stats["evicted"] >= 1
        assert stats["memory_bytes"] <= 1000
        with pytest.raises(KeyError):
            registry.get(ids[0])

    def test_release_frees_memory(self):
        registry = BoundedBufferRegistry(max_bytes=10000)
        bid = registry.put(np.zeros(100, dtype=np.float32))
        before = registry.stats()["memory_bytes"]
        registry.release(bid)
        assert registry.stats()["memory_bytes"] < before

    def test_missing_id_raises_keyerror(self):
        registry = BoundedBufferRegistry()
        with pytest.raises(KeyError):
            registry.get("nope")

    def test_rejects_invalid_budget(self):
        with pytest.raises(ValueError):
            BoundedBufferRegistry(max_bytes=0)

    def test_thread_safety_smoke(self):
        registry = BoundedBufferRegistry(max_bytes=10_000_000)
        errors = []

        def worker():
            try:
                for _ in range(200):
                    registry.put(np.zeros(10, dtype=np.float32))
                    registry.stats()
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert errors == []
        assert registry.stats()["count"] == 800
