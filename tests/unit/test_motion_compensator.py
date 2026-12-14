"""头动补偿测试（P4/G3）。

覆盖：旋转矩阵正交性、纯 yaw/pitch/roll 的语义用例、复合姿态、
±180 环绕、姿态过期/乱序降级、世界参照。
**纯数学测试，不涉及硬件。**
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from echomeet.algorithms.motion.rotating_compensator import (
    RotatingHeadMotionCompensator,
    apply_inverse_rotation,
    rotation_matrix,
)

NS = 1_000_000  # 1 ms


class TestRotationMatrix:
    def test_orthonormal(self):
        for roll, pitch, yaw in [(0, 0, 0), (10, 20, 30), (-5, 15, 170), (0, 90, 45)]:
            r = np.array(rotation_matrix(roll, pitch, yaw))
            assert np.max(np.abs(r @ r.T - np.eye(3))) < 1e-12
            assert np.linalg.det(r) == pytest.approx(1.0, abs=1e-12)

    def test_zero_pose_is_identity(self):
        r = np.array(rotation_matrix(0, 0, 0))
        assert np.allclose(r, np.eye(3))

    def test_forward_vector_under_pure_yaw(self):
        """体坐标正前方向量在世界系中的方位角 = yaw。"""
        for yaw in (0, 30, -30, 90, 180):
            v = np.array(rotation_matrix(0, 0, yaw)) @ np.array([0.0, 0.0, 1.0])
            azimuth = math.degrees(math.atan2(v[1], v[2]))
            assert azimuth == pytest.approx(yaw, abs=1e-6), f"yaw={yaw}"

    def test_yaw_positive_is_left(self):
        """向左为正：yaw=+30 时正前方向量世界方位角 = +30。"""
        v = np.array(rotation_matrix(0, 0, 30)) @ np.array([0.0, 0.0, 1.0])
        assert math.degrees(math.atan2(v[1], v[2])) == pytest.approx(30.0)

    def test_pitch_positive_is_up(self):
        """pitch=+20（抬头）：正前方向量获得向上的分量（x>0）。"""
        v = np.array(rotation_matrix(0, 20, 0)) @ np.array([0.0, 0.0, 1.0])
        assert v[0] > 0.0  # x 是 up
        # 水平投影仍是正前
        assert math.degrees(math.atan2(v[1], v[2])) == pytest.approx(0.0, abs=1e-6)

    def test_roll_keeps_forward_vector(self):
        """roll 是绕前后轴(z)的侧倾，不改变正前方向量本身。"""
        v = np.array(rotation_matrix(15, 0, 0)) @ np.array([0.0, 0.0, 1.0])
        assert v == pytest.approx([0.0, 0.0, 1.0], abs=1e-12)

    def test_roll_rotates_side_vector(self):
        """roll 应旋转"左方"向量 —— 这才是侧倾的作用。"""
        left = np.array([0.0, 1.0, 0.0])  # y = 左
        rotated = np.array(rotation_matrix(15, 0, 0)) @ left
        assert not np.allclose(rotated, left), "roll 未生效"
        assert np.linalg.norm(rotated) == pytest.approx(1.0)


class TestCompensationSemantics:
    """语义用例 —— 这些是补偿正确性的最终裁判。"""

    def test_key_case_head_turns_left_front_object_returns_to_zero(self):
        """头左转 30°：真实正前方物体 array 测得 −30°，补偿后必须回到 0°。"""
        assert apply_inverse_rotation(-30.0, 0, 0, 30) == pytest.approx(0.0, abs=1e-9)

    def test_identity_when_no_rotation(self):
        for az in (0, 45, -60, 179, -179):
            assert apply_inverse_rotation(az, 0, 0, 0) == pytest.approx(az, abs=1e-9)

    def test_yaw_only_matches_expected_world_angle(self):
        # array 测到 0（阵列正前），头左转 30 → 世界中该方向在 +30
        assert apply_inverse_rotation(0.0, 0, 0, 30) == pytest.approx(30.0)
        # 头右转 30 → 世界 -30
        assert apply_inverse_rotation(0.0, 0, 0, -30) == pytest.approx(-30.0)

    def test_pitch_does_not_change_azimuth_for_horizontal_sources(self):
        """纯俯仰时，水平面内声源的方位角在补偿前后基本一致。

        **物理限制说明**：纯 pitch 会把声源抬离阵列水平面，投影回水平面
        后方位角会有几度偏差 —— DOA 只提供方位角（不提供仰角），这个信息
        损失**不可逆**。因此这里检验的是"偏差量级很小"（< 2°），而不是
        严格相等。
        """
        assert apply_inverse_rotation(20.0, 0, 25, 0) == pytest.approx(20.0, abs=2.0)

    def test_pure_yaw_is_exact(self):
        """纯 yaw（左右转头）不含投影损失，往返必须精确。"""
        rng = np.random.default_rng(11)
        for _ in range(50):
            az = float(rng.uniform(-180, 180))
            yaw = float(rng.uniform(-180, 180))
            a = math.radians(az)
            v_world = np.array([0.0, math.sin(a), math.cos(a)])
            r = np.array(rotation_matrix(0, 0, yaw))
            v_array = r.T @ v_world
            measured = math.degrees(math.atan2(v_array[1], v_array[2]))
            assert apply_inverse_rotation(measured, 0, 0, yaw) == pytest.approx(
                az, abs=1e-6
            ), f"az={az} yaw={yaw}"

    def test_composite_yaw_pitch_roll(self):
        """复合姿态（含俯仰）下补偿后方位角与真值相差在数度内。

        误差来源：俯仰引起的投影损失（DOA 无仰角信息），与俯仰角正相关。
        这里检验的是误差**有界且量级合理**，不是严格相等。
        """
        rng = np.random.default_rng(4)
        worst = 0.0
        for _ in range(50):
            az = float(rng.uniform(-90, 90))
            roll = float(rng.uniform(-20, 20))
            pitch = float(rng.uniform(-15, 15))
            yaw = float(rng.uniform(-180, 180))
            a = math.radians(az)
            v_world = np.array([0.0, math.sin(a), math.cos(a)])
            r = np.array(rotation_matrix(roll, pitch, yaw))
            v_array = r.T @ v_world
            measured = math.degrees(math.atan2(v_array[1], v_array[2]))
            restored = apply_inverse_rotation(measured, roll, pitch, yaw)
            err = abs((restored - az + 180) % 360 - 180)
            worst = max(worst, err)
        # 俯仰 15° 时的理论投影损失量级约 4°，取 6° 作为容差
        assert worst < 6.0, f"最大往返误差 {worst:.3f}° 超出预期"

    def test_sanity_roundtrip_extreme_pitch_is_bounded(self):
        """大俯仰角下往返误差有界（不随俯仰角爆炸）。"""
        az, roll, pitch, yaw = 90.0, 10.0, 60.0, -120.0
        a = math.radians(az)
        v_world = np.array([0.0, math.sin(a), math.cos(a)])
        r = np.array(rotation_matrix(roll, pitch, yaw))
        v_array = r.T @ v_world
        measured = math.degrees(math.atan2(v_array[1], v_array[2]))
        restored = apply_inverse_rotation(measured, roll, pitch, yaw)
        err = abs((restored - az + 180) % 360 - 180)
        assert err < 10.0, f"误差 {err:.2f}° 过大"

    def test_wrap_around_180(self):
        # 头左转 170，array 测到 +170 → 世界 340 = -20
        result = apply_inverse_rotation(170.0, 0, 0, 170)
        assert result == pytest.approx(-20.0, abs=1e-6)

    def test_sanity_random_roundtrip_extreme_pitch(self):
        """大俯仰角下往返误差有界（不随俯仰角爆炸）。"""
        az, roll, pitch, yaw = 90.0, 10.0, 60.0, -120.0
        a = math.radians(az)
        v_world = np.array([0.0, math.sin(a), math.cos(a)])
        r = np.array(rotation_matrix(roll, pitch, yaw))
        v_array = r.T @ v_world
        measured = math.degrees(math.atan2(v_array[1], v_array[2]))
        restored = apply_inverse_rotation(measured, roll, pitch, yaw)
        err = abs((restored - az + 180) % 360 - 180)
        assert err < 10.0, f"误差 {err:.2f}° 过大"


class TestCompensatorStates:
    def make(self) -> RotatingHeadMotionCompensator:
        return RotatingHeadMotionCompensator(max_pose_age_ns=200 * NS)

    def test_no_pose_degrades(self):
        comp = self.make()
        result = comp.compensate(30.0, mono_ns=1000 * NS)
        assert result.compensated is False
        assert result.azimuth_head_deg is None
        assert result.azimuth_world_relative_deg is None
        assert result.azimuth_array_deg == 30.0
        assert comp.diagnostics.degradations_no_pose == 1

    def test_fresh_pose_compensates(self):
        comp = self.make()
        comp.update_pose(0, 0, 30.0, mono_ns=100 * NS)
        result = comp.compensate(-30.0, mono_ns=150 * NS)
        assert result.compensated is True
        assert result.azimuth_head_deg == pytest.approx(0.0, abs=1e-9)
        assert result.imu_age_ns == 50 * NS

    def test_stale_pose_degrades(self):
        comp = self.make()
        comp.update_pose(0, 0, 30.0, mono_ns=100 * NS)
        # 音频时刻距姿态 201ms > 200ms 上限
        result = comp.compensate(-30.0, mono_ns=301 * NS)
        assert result.compensated is False
        assert result.azimuth_head_deg is None
        assert result.imu_age_ns == 201 * NS
        assert comp.diagnostics.degradations_stale_pose == 1

    def test_future_pose_degrades(self):
        """姿态时戳比音频还新（时戳错乱）→ 降级。"""
        comp = self.make()
        comp.update_pose(0, 0, 30.0, mono_ns=500 * NS)
        result = comp.compensate(0.0, mono_ns=100 * NS)
        assert result.compensated is False

    def test_out_of_order_pose_rejected(self):
        comp = self.make()
        comp.update_pose(0, 0, 10.0, mono_ns=200 * NS)
        comp.update_pose(0, 0, 20.0, mono_ns=100 * NS)  # 乱序
        assert comp.diagnostics.poses_rejected_out_of_order == 1
        assert comp.current_pose.yaw_deg == 10.0  # 仍是旧姿态

    def test_world_reference_subtracts(self):
        comp = self.make()
        comp.set_world_reference(-10.0)
        comp.update_pose(0, 0, 0.0, mono_ns=10 * NS)
        result = comp.compensate(30.0, mono_ns=20 * NS)
        assert result.azimuth_head_deg == pytest.approx(30.0)
        assert result.azimuth_world_relative_deg == pytest.approx(40.0)

    def test_no_reference_gives_none_world(self):
        comp = self.make()
        comp.update_pose(0, 0, 0.0, mono_ns=10 * NS)
        result = comp.compensate(30.0, mono_ns=20 * NS)
        assert result.azimuth_head_deg == pytest.approx(30.0)
        assert result.azimuth_world_relative_deg is None
        assert comp.diagnostics.degradations_no_reference == 1

    def test_clear_reference(self):
        comp = self.make()
        comp.set_world_reference(0.0)
        comp.clear_world_reference()
        comp.update_pose(0, 0, 0.0, mono_ns=0)
        result = comp.compensate(10.0, mono_ns=NS)
        assert result.azimuth_world_relative_deg is None

    def test_invalid_age_threshold_rejected(self):
        with pytest.raises(ValueError, match="有效期"):
            RotatingHeadMotionCompensator(max_pose_age_ns=0)

    def test_diagnostics_summary(self):
        comp = self.make()
        comp.update_pose(0, 0, 0.0, mono_ns=0)
        comp.compensate(0.0, mono_ns=NS)
        text = comp.diagnostics.describe()
        assert "补偿 1 次" in text

    def test_keeps_pre_and_post_compensation(self):
        """合同要求：补偿前后的结果都要保留。"""
        comp = self.make()
        comp.update_pose(0, 0, 45.0, mono_ns=0)
        result = comp.compensate(10.0, mono_ns=NS)
        assert result.azimuth_array_deg == 10.0  # 补偿前
        assert result.azimuth_head_deg == pytest.approx(55.0)  # 补偿后
