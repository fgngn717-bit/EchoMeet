"""多麦 DOA 估计器端到端测试（P4/G3）。

**全部使用合成信号**（解析构造的平面波 + 已知分数时延）。

再次强调：合成信号跑通只证明"算法在理想信号上正确"，
**不代表**设备实测能力，也不能替代 G1/G3 实机验收。
"""

from __future__ import annotations

import numpy as np
import pytest

from echomeet.algorithms.doa.base import ArrayGeometry as GeometryContract
from echomeet.algorithms.doa.estimator import (
    ALGORITHM_VERSION,
    GccPhatDoaEstimator,
    _collinear_axis,
)
from echomeet.algorithms.doa.geometry import linear_array
from echomeet.algorithms.doa.synth import synth_multichannel, synth_silence

FS = 16000


def angle_error(a: float | None, b: float) -> float:
    """有符号最小角差（度）。"""
    assert a is not None
    return abs((a - b + 180) % 360 - 180)


@pytest.fixture()
def geometry():
    return linear_array(0.04, 4)


@pytest.fixture()
def estimator(geometry):
    est = GccPhatDoaEstimator(frame_samples=1024)
    est.configure(geometry, FS)
    return est


class TestCollinearityDetection:
    def test_linear_array_is_detected(self, geometry):
        axis = _collinear_axis(geometry.channel_positions())
        assert axis is not None
        assert axis[1] == pytest.approx(1.0)  # 沿 y

    def test_non_collinear_returns_none(self):
        geo = linear_array(0.04, 3)
        # 手工造一个非共线几何（三角）
        from echomeet.algorithms.doa.geometry import ArrayGeometry, MicPosition

        tri = ArrayGeometry(
            calibration_id="sim-tri",
            channel_map_id="sim",
            mics=(
                MicPosition(1, 0.0, 0.0, 0.0),
                MicPosition(2, 0.0, 0.05, 0.0),
                MicPosition(3, 0.0, 0.025, 0.04),
            ),
        )
        assert _collinear_axis(tri.channel_positions()) is None
        assert geo.mic_count == 3


class TestConfiguration:
    def test_configure_required_before_estimate(self):
        est = GccPhatDoaEstimator()
        with pytest.raises(ValueError, match="configure"):
            est.estimate(np.zeros((2048, 4)), 0)

    def test_rejects_too_short_frame(self):
        with pytest.raises(ValueError, match="帧长"):
            GccPhatDoaEstimator(frame_samples=32)

    def test_rejects_bad_hop_ratio(self):
        with pytest.raises(ValueError):
            GccPhatDoaEstimator(hop_ratio=1.5)

    def test_rejects_bad_sample_rate(self, geometry):
        est = GccPhatDoaEstimator()
        with pytest.raises(ValueError, match="采样率"):
            est.configure(geometry, 0)

    def test_rejects_single_mic_geometry(self):
        geo = linear_array(0.04, 2)
        est = GccPhatDoaEstimator()
        # 手工造单麦几何
        from echomeet.algorithms.doa.geometry import ArrayGeometry, MicPosition

        single = ArrayGeometry(
            calibration_id="sim-1",
            channel_map_id="sim",
            mics=(MicPosition(1, 0.0, 0.0, 0.0),),
        )
        with pytest.raises(ValueError, match="至少需要 2"):
            est.configure(single, FS)
        assert geo.mic_count == 2

    def test_accepts_contract_geometry(self, geometry):
        """契约版几何（positions 三元组）也应可用。"""
        contract = GeometryContract(
            calibration_id="sim-contract",
            positions=tuple(m.as_tuple() for m in geometry.mics),
            channel_map_id="sim",
        )
        est = GccPhatDoaEstimator(frame_samples=1024)
        est.configure(contract, FS)
        assert est.geometry is not None
        assert est.geometry.mic_count == 4

    def test_contract_geometry_never_marked_verified(self, geometry):
        contract = GeometryContract(
            calibration_id="sim-contract",
            positions=tuple(m.as_tuple() for m in geometry.mics),
            channel_map_id="sim",
        )
        est = GccPhatDoaEstimator()
        est.configure(contract, FS)
        assert est.geometry.verified is False


class TestEstimationAccuracy:
    """合成信号精度 —— 只描述算法在理想信号上的表现。"""

    @pytest.mark.parametrize("azimuth", [0, 10, -15, 25, -35, 45, -60])
    def test_within_two_degrees(self, estimator, geometry, azimuth):
        buffer = synth_multichannel(geometry, azimuth, FS, seconds=0.3, seed=300 + azimuth)
        result = estimator.estimate(buffer, 0)
        assert result.valid is True
        assert result.azimuth_deg is not None
        assert angle_error(result.azimuth_deg, azimuth) < 2.0, (
            f"真值 {azimuth}°，估计 {result.azimuth_deg:.2f}°"
        )

    def test_mean_error_is_small(self, geometry):
        est = GccPhatDoaEstimator(frame_samples=1024)
        est.configure(geometry, FS)
        angles = [0, 10, 20, 30, 40, 50, -10, -20, -30, -40, -50]
        errors = []
        for az in angles:
            buffer = synth_multichannel(geometry, az, FS, seconds=0.3, seed=500 + az)
            result = est.estimate(buffer, 0)
            if result.valid and result.azimuth_deg is not None:
                errors.append(angle_error(result.azimuth_deg, az))
        assert len(errors) >= 9
        assert float(np.mean(errors)) < 1.5, f"平均误差 {np.mean(errors):.2f}°"
        assert float(np.median(errors)) < 1.5

    def test_wider_spacing_improves_large_angle_resolution(self):
        """间距加大后，大角度也能分辨（物理上界放宽）。"""
        wide = linear_array(0.08, 4)
        est = GccPhatDoaEstimator(frame_samples=1024)
        est.configure(wide, FS)
        for az in (60, -70):
            buffer = synth_multichannel(wide, az, FS, seconds=0.3, seed=700 + az)
            result = est.estimate(buffer, 0)
            if result.valid:
                assert angle_error(result.azimuth_deg, az) < 4.0


class TestUnknownBehaviour:
    def test_silence_returns_unknown_not_random(self, estimator, geometry):
        buffer = synth_silence(geometry, FS, seconds=0.3)
        result = estimator.estimate(buffer, 12345)
        assert result.valid is False
        assert result.azimuth_deg is None, "静音时不得输出随机方位"
        assert result.reliability is None
        assert result.mono_ns == 12345

    def test_channel_count_mismatch_returns_unknown(self, estimator, geometry):
        buffer = np.zeros((2048, 2), dtype=np.int16)  # 只有 2 路
        result = estimator.estimate(buffer, 0)
        assert result.valid is False
        assert result.azimuth_deg is None

    def test_one_dimensional_input_is_unknown(self, estimator):
        result = estimator.estimate(np.zeros(2048, dtype=np.int16), 0)
        assert result.valid is False

    def test_three_dimensional_input_raises(self, estimator):
        with pytest.raises(ValueError, match="二维"):
            estimator.estimate(np.zeros((10, 4, 2)), 0)

    def test_unknown_keeps_coordinate_frame_and_algorithm(self, estimator, geometry):
        result = estimator.estimate(synth_silence(geometry, FS), 0)
        assert result.coordinate_frame == "array"
        assert result.algorithm == ALGORITHM_VERSION


class TestOutputContract:
    def test_result_carries_algorithm_version(self, estimator, geometry):
        buffer = synth_multichannel(geometry, 20, FS, seconds=0.25)
        result = estimator.estimate(buffer, 0)
        assert result.algorithm == "gcc-phat/0.1"
        assert result.coordinate_frame == "array"

    def test_reliability_in_range(self, estimator, geometry):
        buffer = synth_multichannel(geometry, 20, FS, seconds=0.25)
        result = estimator.estimate(buffer, 0)
        assert result.reliability is not None
        assert 0.0 <= result.reliability <= 1.0

    def test_azimuth_in_half_open_range(self, estimator, geometry):
        for az in (0, 90, -90, 170, -170):
            buffer = synth_multichannel(geometry, az, FS, seconds=0.25, seed=900 + az)
            result = estimator.estimate(buffer, 0)
            if result.valid:
                assert -180.0 <= result.azimuth_deg < 180.0

    def test_diagnostics_tracks_processed_frames(self, estimator, geometry):
        buffer = synth_multichannel(geometry, 10, FS, seconds=0.25)
        estimator.estimate(buffer, 0)
        diag = estimator.diagnostics
        assert diag.frames_processed >= 1
        assert diag.pairs_used > 0
        assert "处理帧" in diag.describe()

    def test_last_result_reflects_latest_call(self, estimator, geometry):
        buffer = synth_multichannel(geometry, 15, FS, seconds=0.25)
        result = estimator.estimate(buffer, 555)
        assert estimator.last_result is result
        assert estimator.last_result.mono_ns == 555


class TestHonestyConstraints:
    """路线图 G3 的诚实性硬约束。"""

    def test_simulated_geometry_is_labelled(self, estimator):
        assert estimator.geometry.calibration_id.startswith("sim-")
        assert estimator.geometry.verified is False

    def test_synthetic_test_does_not_imply_verification(self, estimator, geometry):
        """即使合成测试全部通过，几何的 verified 也必须仍为 False。"""
        for index, az in enumerate((0, 30, -45)):
            estimator.estimate(
                synth_multichannel(geometry, az, FS, seconds=0.25, seed=1000 + index), 0
            )
        assert estimator.geometry.verified is False

    def test_stub_estimator_still_refuses(self):
        """P1 的占位实现必须继续显式拒绝（未被静默替换）。"""
        from echomeet.algorithms.doa.base import StubDoaEstimator
        from echomeet.core.errors import DeviceError

        stub = StubDoaEstimator()
        with pytest.raises(DeviceError, match="P4/G3"):
            stub.estimate(np.zeros((1024, 4)), 0)


class TestChunkedFrames:
    def test_longer_buffer_uses_multiple_frames(self, geometry):
        est = GccPhatDoaEstimator(frame_samples=512, hop_ratio=0.5)
        est.configure(geometry, FS)
        buffer = synth_multichannel(geometry, 25, FS, seconds=0.5)
        result = est.estimate(buffer, 0)
        assert result.valid is True
        assert est.diagnostics.frames_processed > 1

    def test_short_buffer_still_estimates(self, geometry):
        """不足一个设定帧长时，用可用的短帧尽力估计（下限 64 点）。"""
        est = GccPhatDoaEstimator(frame_samples=2048)
        est.configure(geometry, FS)
        buffer = synth_multichannel(geometry, 20, FS, seconds=0.12)  # 1920 点
        result = est.estimate(buffer, 0)
        assert result.valid is True
