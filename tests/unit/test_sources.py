"""SimulatedSource / ReplaySource / LiveSource 测试（P1）。"""

from __future__ import annotations

import pytest

from echomeet.core.errors import DeviceError, SourceModeError
from echomeet.core.session import SessionManager
from echomeet.core.status import SourceMode
from echomeet.sources.live import LiveSource
from echomeet.sources.replay import ReplaySource, load_recording, write_recording
from echomeet.sources.simulated import SimulatedSource
from echomeet.sources.scenarios import demo_stream, fixed_single_source
from tests.helpers import make_bus


class TestSimulatedSource:
    def test_run_all_publishes_events(self):
        bus, sessions = make_bus(mode=SourceMode.SIMULATED)
        seen: list = []
        bus.subscribe(lambda e: seen.append(e))
        source = SimulatedSource(fixed_single_source(frames=3), "sim:test")
        source.bind(sessions.active)
        published = source.run_all(bus)
        assert len(published) == 6  # 3 音频帧 + 3 DOA
        assert [e.event_id for e in seen] == [e.event_id for e in published]
        assert [e.sequence for e in published] == list(range(6))

    def test_bind_required(self):
        bus, _ = make_bus(mode=SourceMode.SIMULATED)
        source = SimulatedSource(fixed_single_source(frames=1))
        with pytest.raises(SourceModeError):
            source.run_all(bus)

    def test_tick_requires_start(self):
        bus, sessions = make_bus(mode=SourceMode.SIMULATED)
        source = SimulatedSource(fixed_single_source(frames=1))
        source.bind(sessions.active)
        assert source.tick(bus) == 0  # 未 start，不发布

    def test_tick_publishes_due_events(self):
        bus, sessions = make_bus(mode=SourceMode.SIMULATED)
        source = SimulatedSource(fixed_single_source(frames=3))
        source.bind(sessions.active)
        source.start(bus)
        # 尚未到期：第一步 offset 32ms
        assert source.tick(bus) == 0
        # 把虚拟起点前移 1s，步骤全部到期
        source._started_at_ns -= 1_000_000_000
        assert source.tick(bus) >= 1
        source.stop()
        assert not source.has_pending


class TestReplaySource:
    def test_record_and_replay_preserves_origin(self, tmp_path):
        # 1) 录制一个模拟会话
        bus, sessions = make_bus(mode=SourceMode.SIMULATED)
        recorded: list = []
        bus.subscribe(lambda e: recorded.append(e))
        sim = SimulatedSource(fixed_single_source(frames=3), "sim:orig")
        sim.bind(sessions.active)
        sim.run_all(bus)

        path = tmp_path / "rec.jsonl"
        assert write_recording(path, recorded) == 6
        loaded = load_recording(path)
        assert len(loaded) == 6
        assert all(e.origin.mode is SourceMode.SIMULATED for e in loaded)

        # 2) 回放：模式变 replay，原始来源保留，event_id 不变
        bus2, sessions2 = make_bus(mode=SourceMode.REPLAY)
        replayed: list = []
        bus2.subscribe(lambda e: replayed.append(e))
        replay = ReplaySource(path, "replay:test")
        replay.bind(sessions2.active)
        replay.start(bus2)

        assert len(replayed) == 6
        for original, again in zip(loaded, replayed):
            assert again.event_id == original.event_id  # 可追溯
            assert again.source_mode is SourceMode.REPLAY
            assert again.origin.mode is SourceMode.SIMULATED  # 原始来源不丢
            assert again.origin.source_id == "sim:orig"

    def test_same_fixture_replay_twice_identical_sequence(self, tmp_path):
        bus, sessions = make_bus(mode=SourceMode.SIMULATED)
        recorded: list = []
        bus.subscribe(lambda e: recorded.append(e))
        sim = SimulatedSource(fixed_single_source(frames=2), "sim:orig")
        sim.bind(sessions.active)
        sim.run_all(bus)
        path = tmp_path / "rec.jsonl"
        write_recording(path, recorded)

        results = []
        for _ in range(2):
            bus_r, sessions_r = make_bus(mode=SourceMode.REPLAY)
            got: list = []
            bus_r.subscribe(lambda e: got.append(e))
            replay = ReplaySource(path)
            replay.bind(sessions_r.active)
            replay.start(bus_r)
            results.append(
                [(e.event_id, e.event_type, e.payload) for e in got]
            )
        assert results[0] == results[1]  # 同一夹具重放产生相同事件序列

    def test_replayed_events_not_expired(self, tmp_path):
        """回放事件的时间戳平移到当前时钟，不得因旧时间戳被误判过期。"""
        bus, sessions = make_bus(mode=SourceMode.SIMULATED)
        recorded: list = []
        bus.subscribe(lambda e: recorded.append(e))
        sim = SimulatedSource(fixed_single_source(frames=2), "sim:orig")
        sim.bind(sessions.active)
        sim.run_all(bus)
        path = tmp_path / "rec.jsonl"
        write_recording(path, recorded)

        # 真实时钟的总线（非固定 clock）
        from echomeet.core.timebase import now_monotonic_ns

        sessions_r = SessionManager()
        sessions_r.start_session(SourceMode.REPLAY)
        from echomeet.sources.bus import EventBus

        bus_r = EventBus(sessions_r, clock=now_monotonic_ns)
        got: list = []
        bus_r.subscribe(lambda e: got.append(e))
        replay = ReplaySource(path)
        replay.bind(sessions_r.active)
        replay.start(bus_r)  # 若过期会被 ExpiredEventError 拒绝
        assert len(got) == 4


class TestLiveSource:
    def test_live_source_refuses_to_start(self):
        class StubLive(LiveSource):
            def open(self) -> None:  # pragma: no cover
                return None

        bus, _ = make_bus(mode=SourceMode.LIVE)
        source = StubLive("live:xvf3800")
        with pytest.raises(DeviceError):
            source.start(bus)
