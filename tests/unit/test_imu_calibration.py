"""IMU 标定与 yaw 处理测试（P3/G2）。

覆盖：圆周均值归零、±180 环绕、unwrap 累计角、装配方向、漂移观测。
全部为纯算术测试，不涉及硬件。
"""

from __future__ import annotations

import pytest

from echomeet.devices.imu.calibration import (
    ImuMount,
    compute_zero_calibration,
    measure_drift,
    unwrap_sequence,
)


class TestZeroCalibration:
    def test_mean_of_offset_samples(self):
        cal = compute_zero_calibration([10.0, 10.2, 9.8, 10.1])
        assert cal.yaw_offset_deg == pytest.approx(10.025, abs=0.05)
        assert cal.sample_count == 4

    def test_apply_subtracts_offset_and_wraps(self):
        cal = compute_zero_calibration([30.0])
        assert cal.apply(30.0) == pytest.approx(0.0, abs=1e-9)
        assert cal.apply(40.0) == pytest.approx(10.0, abs=1e-9)

    def test_apply_wraps_across_180_boundary(self):
        cal = compute_zero_calibration([170.0])
        # 170° 归零后，-175° 应变为 +15°（而不是 -345°）
        assert cal.apply(-175.0) == pytest.approx(15.0, abs=1e-6)

    def test_circular_mean_handles_180_crossover(self):
        """采样跨越 ±180 时应得到 ±180 附近的均值，而不是 0°。

        这是朴素算术平均的经典错误；圆周均值用 sin/cos 避免它。
        """
        cal = compute_zero_calibration([179.0, -179.0])
        assert abs(cal.yaw_offset_deg) == pytest.approx(180.0, abs=0.5)

    def test_empty_samples_raises(self):
        with pytest.raises(ValueError, match="至少一个"):
            compute_zero_calibration([])

    def test_fully_cancelling_samples_raises(self):
        """0° 与 180° 抵消时无法确定朝向，必须报错而非瞎猜。"""
        with pytest.raises(ValueError, match="抵消"):
            compute_zero_calibration([0.0, 180.0])

    def test_describe_states_relative_reference(self):
        cal = compute_zero_calibration([5.0])
        text = cal.describe()
        assert "相对基准" in text
        assert "非世界坐标" in text


class TestUnwrap:
    def test_removes_180_jump(self):
        raw = [170.0, 175.0, -180.0, -175.0, -170.0]
        unwrapped = unwrap_sequence(raw)
        assert unwrapped[0] == 170.0
        assert unwrapped[-1] == 190.0
        # 每一步增量都应是连续的小角度
        deltas = [b - a for a, b in zip(unwrapped, unwrapped[1:])]
        assert all(abs(d) <= 180.0 for d in deltas)

    def test_negative_direction_crossing(self):
        raw = [-170.0, -175.0, 180.0, 175.0]
        unwrapped = unwrap_sequence(raw)
        assert unwrapped[-1] == pytest.approx(-185.0, abs=1e-6)

    def test_empty_returns_empty(self):
        assert unwrap_sequence([]) == []

    def test_single_value(self):
        assert unwrap_sequence([42.0]) == [42.0]

    def test_monotonic_rotation_accumulates_past_360(self):
        """连续两整圈后累计角应约 720°，unwrap 不能回绕丢失圈数。"""
        raw = []
        angle = 0.0
        for _ in range(72):
            angle = (angle + 10.0 + 180.0) % 360.0 - 180.0
            raw.append(angle)
        unwrapped = unwrap_sequence(raw)
        assert unwrapped[-1] == pytest.approx(720.0, abs=1.0)


class TestImuMount:
    def test_identity_mount_is_unverified_by_default(self):
        mount = ImuMount()
        assert mount.verified is False
        assert "未验证" in mount.describe()

    def test_identity_conversion_keeps_angles(self):
        mount = ImuMount()
        r, p, y = mount.to_head_angles(1.0, 2.0, 3.0)
        assert (r, p, y) == pytest.approx((1.0, 2.0, 3.0))

    def test_yaw_offset_rotates_heading(self):
        mount = ImuMount(yaw_offset_deg=90.0)
        _, _, y = mount.to_head_angles(0.0, 0.0, 0.0)
        assert y == pytest.approx(-90.0)

    def test_inverted_axes(self):
        mount = ImuMount(invert_yaw=True)
        _, _, y = mount.to_head_angles(0.0, 0.0, 30.0)
        assert y == pytest.approx(-30.0)

    def test_verified_flag_reflected_in_description(self):
        mount = ImuMount(verified=True)
        assert "已实测核对" in mount.describe()


class TestDriftMeasurement:
    def test_measures_small_drift(self):
        yaws = [0.0, 0.5, 1.0, 1.5, 2.0]
        stamps = [0.0, 1.0, 2.0, 3.0, 4.0]
        report = measure_drift(yaws, stamps)
        assert report.drift_deg == pytest.approx(2.0)
        assert report.drift_rate_dps == pytest.approx(0.5)
        assert report.sample_count == 5

    def test_wraps_shortest_path(self):
        """跨 ±180 的极小漂移不应被算成 ~359°。"""
        report = measure_drift([179.5, -179.8], [0.0, 1.0])
        assert abs(report.drift_deg) == pytest.approx(0.7, abs=1e-6)

    def test_rejects_insufficient_samples(self):
        with pytest.raises(ValueError, match="至少 2 个"):
            measure_drift([1.0], [0.0])

    def test_rejects_mismatched_lengths(self):
        with pytest.raises(ValueError, match="数量一致"):
            measure_drift([1.0, 2.0], [0.0])

    def test_rejects_non_positive_duration(self):
        with pytest.raises(ValueError, match="为正"):
            measure_drift([1.0, 2.0], [2.0, 2.0])

    def test_description_disclaims_absolute_heading(self):
        report = measure_drift([0.0, 1.0], [0.0, 1.0])
        text = report.describe()
        assert "绝对世界方向" in text
