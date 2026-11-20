"""确定性场景夹具测试（P1）。"""

from __future__ import annotations

import pytest

from echomeet.core.angles import circular_distance
from echomeet.core.events import EventType
from echomeet.core.status import SourceMode
from echomeet.sources.scenarios import (
    build_envelopes,
    device_disconnect,
    demo_stream,
    expired_events,
    fixed_single_source,
    imu_rotation,
    moving_single_source,
    scenario_event_id,
    time_jump,
)

BASE_NS = 1_000_000_000


class TestDeterminism:
    def test_same_fixture_same_event_ids(self):
        envs1 = build_envelopes(moving_single_source(), "s1", "sim:t", BASE_NS)
        envs2 = build_envelopes(moving_single_source(), "s2", "sim:t2", BASE_NS)
        assert [e.event_id for e in envs1] == [e.event_id for e in envs2]

    def test_event_id_differs_by_index(self):
        assert scenario_event_id("sc", 0) != scenario_event_id("sc", 1)

    def test_all_marked_simulated(self):
        for env in build_envelopes(demo_stream(), "s", "sim:t", BASE_NS):
            assert env.source_mode is SourceMode.SIMULATED
            assert env.origin.mode is SourceMode.SIMULATED

    def test_sequences_strictly_increasing(self):
        envs = build_envelopes(demo_stream(), "s", "sim:t", BASE_NS)
        assert [e.sequence for e in envs] == list(range(len(envs)))

    def test_timestamps_accumulate_offsets(self):
        envs = build_envelopes(fixed_single_source(frames=2), "s", "sim:t", BASE_NS)
        assert envs[0].monotonic_ns > BASE_NS
        assert all(a.monotonic_ns < b.monotonic_ns for a, b in zip(envs, envs[1:]))


class TestMovingSingleSource:
    def test_azimuth_moves_from_start_to_end(self):
        envs = build_envelopes(moving_single_source(-90, 90, 5), "s", "sim:t", BASE_NS)
        doa = [e.payload.azimuth_deg for e in envs if e.event_type is EventType.DOA_ESTIMATE]
        assert doa[0] == pytest.approx(-90.0)
        assert doa[4] == pytest.approx(90.0)

    def test_boundary_angles_wrapped(self):
        envs = build_envelopes(moving_single_source(), "s", "sim:t", BASE_NS)
        doa = [e.payload.azimuth_deg for e in envs]
        # 追加的 ±179 环绕样本：圆周距离应为 2°
        assert circular_distance(doa[-1], doa[-2]) == pytest.approx(2.0)


class TestImuRotation:
    def test_yaw_steps_and_wrap(self):
        envs = build_envelopes(imu_rotation(total_yaw_deg=170.0, samples=17), "s", "sim:t", BASE_NS)
        yaws = [e.payload.yaw_deg for e in envs]
        assert yaws[0] == pytest.approx(10.0)
        assert max(yaws) <= 180.0 and min(yaws) >= -180.0
        # 170° 总转角：首末圆周距离应接近 170°
        assert circular_distance(yaws[0], yaws[-1]) == pytest.approx(160.0)


class TestDeviceDisconnect:
    def test_state_transitions(self):
        envs = build_envelopes(device_disconnect(), "s", "sim:t", BASE_NS)
        states = [e.payload.state for e in envs]
        assert states == ["STREAMING", "DISCONNECTED", "ERROR", "DETECTED"]
        # 状态事件不过期
        assert all(e.expires_monotonic_ns is None for e in envs)


class TestExpiredEvents:
    def test_short_ttl(self):
        envs = build_envelopes(expired_events(), "s", "sim:t", BASE_NS)
        for env in envs:
            assert env.expires_monotonic_ns - env.monotonic_ns == 1_000_000


class TestTimeJump:
    def test_large_gaps_present(self):
        envs = build_envelopes(time_jump(), "s", "sim:t", BASE_NS)
        gaps = [b.monotonic_ns - a.monotonic_ns for a, b in zip(envs, envs[1:])]
        assert gaps[0] == pytest.approx(5_000_000_000)
        assert gaps[1] == pytest.approx(60_000_000_000)
