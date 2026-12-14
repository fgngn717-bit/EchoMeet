"""GCC-PHAT 与时延估计测试（P4/G3）。

**全部使用合成信号**：验证的是"算法在理想平面波信号上的数学正确性"。
**不能**据此宣称任何实测精度、也不能替代 G1/G3 实机验收。
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from echomeet.algorithms.doa.gcc_phat import (
    MIN_FRAME_SAMPLES,
    delay_to_azimuth_1d,
    energy_vad,
    gcc_phat,
    max_lag_from_geometry,
)
from echomeet.algorithms.doa.geometry import (
    SOUND_SPEED_MPS,
    MicPosition,
    linear_array,
    load_geometry,
    save_geometry,
)
from echomeet.algorithms.doa.synth import expected_tdoa_samples, fractional_delay, unit_direction

FS = 16000


# ---------------------------------------------------------------- 符号约定


class TestLagSignConvention:
    """符号约定是最容易出错的地方，必须锁死。"""

    def test_roll_positive_means_y_lagged(self):
        """``np.roll(x, D)`` 使 ``b[k] = a[k-D]``，即 b 滞后 D → lag 应为 +D。"""
        rng = np.random.default_rng(1)
        a = rng.normal(0, 3000, 4096)
        for D in (1, 3, 7):
            r = gcc_phat(a, np.roll(a, D), FS, max_lag_samples=32)
            assert r.lag_samples == pytest.approx(D, abs=0.02), f"D={D}"

    def test_roll_negative_means_y_leads(self):
        rng = np.random.default_rng(1)
        a = rng.normal(0, 3000, 4096)
        for D in (2, 5, 9):
            r = gcc_phat(a, np.roll(a, -D), FS, max_lag_samples=32)
            assert r.lag_samples == pytest.approx(-D, abs=0.02), f"D={D}"

    def test_explicit_zero_padded_delay(self):
        """显式零填充构造（无 roll 的循环歧义）。"""
        rng = np.random.default_rng(7)
        n, D = 4096, 6
        a = rng.normal(0, 3000, n)
        b = np.concatenate([np.zeros(D), a[: n - D]])
        r = gcc_phat(a, b, FS, max_lag_samples=32)
        assert r.lag_samples == pytest.approx(D, abs=0.05)


class TestFractionalPrecision:
    def test_sub_sample_accuracy(self):
        """分数时延精度应优于 0.2 个采样点。"""
        rng = np.random.default_rng(5)
        base = rng.normal(0, 3000, 16384)
        for tau in (0.972, -1.449, 2.366, 3.958, -3.2):
            shifted = fractional_delay(base, tau)
            r = gcc_phat(base, shifted, FS, max_lag_samples=64)
            assert r.valid
            assert r.lag_samples == pytest.approx(tau, abs=0.2), f"tau={tau}"

    def test_zero_delay_is_exact(self):
        rng = np.random.default_rng(3)
        a = rng.normal(0, 3000, 4096)
        r = gcc_phat(a, a, FS, max_lag_samples=32)
        assert abs(r.lag_samples) < 0.01
        # 可靠性是峰值显著度（不是概率），完全一致的信号也应很高但不必等于 1
        assert r.reliability > 0.8


# ---------------------------------------------------------------- 无效与边界


class TestInvalidCases:
    def test_silent_frames_are_invalid(self):
        zeros = np.zeros(4096)
        r = gcc_phat(zeros, zeros, FS, max_lag_samples=32)
        assert r.valid is False
        assert "静音" in r.reason

    def test_too_short_frame_rejected(self):
        r = gcc_phat(np.ones(10), np.ones(10), FS, max_lag_samples=4)
        assert r.valid is False
        assert "过短" in r.reason
        assert MIN_FRAME_SAMPLES == 64

    def test_length_mismatch_rejected(self):
        r = gcc_phat(np.ones(4096), np.ones(2048), FS, max_lag_samples=8)
        assert r.valid is False
        assert "长度" in r.reason

    def test_invalid_sample_rate_raises(self):
        a = np.random.default_rng(0).normal(0, 1, 4096)
        with pytest.raises(ValueError, match="采样率"):
            gcc_phat(a, a, 0, max_lag_samples=8)

    def test_peak_outside_physical_bound_is_invalid(self):
        """人为给出远超物理上界的时延 —— 必须判无效而不是硬报一个方向。"""
        rng = np.random.default_rng(9)
        n = 8192
        a = rng.normal(0, 3000, n)
        b = np.concatenate([np.zeros(50), a[: n - 50]])  # 滞后 50 点
        # 但声明上界只有 4 点（对应 4 cm 间距 @ 16 kHz）
        r = gcc_phat(a, b, FS, max_lag_samples=4)
        assert r.valid is False
        assert "物理上界" in r.reason

    def test_reliability_is_not_a_probability_claim(self):
        """可靠性只在 [0,1]，但语义是峰值显著度，不是概率。"""
        rng = np.random.default_rng(2)
        a = rng.normal(0, 3000, 4096)
        r = gcc_phat(a, np.roll(a, 3), FS, max_lag_samples=32)
        assert 0.0 <= r.reliability <= 1.0


# ---------------------------------------------------------------- 物理上界


class TestPhysicalBound:
    def test_max_lag_matches_geometry(self):
        # 4 cm 间距 → 0.04/343*16000 = 1.866 点 → 向上取整 2
        assert max_lag_from_geometry(0.04, FS) == 2
        # 12 cm → 5.598 → 6
        assert max_lag_from_geometry(0.12, FS) == 6
        # 8 cm @ 48 kHz → 11.19 → 12
        assert max_lag_from_geometry(0.08, 48000) == 12

    def test_margin_widens_bound(self):
        strict = max_lag_from_geometry(0.1, FS, margin=1.0)
        loose = max_lag_from_geometry(0.1, FS, margin=2.0)
        assert loose >= strict

    def test_rejects_negative_inputs(self):
        with pytest.raises(ValueError):
            max_lag_from_geometry(-0.1, FS)
        with pytest.raises(ValueError):
            max_lag_from_geometry(0.1, 0)


# ---------------------------------------------------------------- VAD


class TestEnergyVad:
    def test_loud_signal_is_active(self):
        rng = np.random.default_rng(4)
        active, dbfs = energy_vad(rng.normal(0, 3000, 1024).astype(np.int16))
        assert active is True
        assert dbfs > -30

    def test_silence_is_inactive(self):
        active, dbfs = energy_vad(np.zeros(1024))
        assert active is False
        assert dbfs == -240.0

    def test_quiet_noise_below_threshold(self):
        rng = np.random.default_rng(4)
        quiet = rng.normal(0, 5, 1024).astype(np.int16)
        active, _ = energy_vad(quiet, threshold_dbfs=-50.0)
        assert active is False

    def test_float_input_in_unit_scale(self):
        """[-1, 1] 浮点输入也应正确换算 dBFS。"""
        t = np.linspace(0, 100, 4096)
        wave = 0.5 * np.sin(t)
        active, dbfs = energy_vad(wave)  # 0.5 幅度 → -6 dBFS
        assert active is True
        assert dbfs == pytest.approx(-9.0, abs=1.0)

    def test_empty_frame(self):
        active, dbfs = energy_vad([])
        assert active is False
        assert dbfs == -240.0


# ---------------------------------------------------------------- 1D 换算


class TestDelayToAzimuth:
    def test_zero_delay_is_broadside(self):
        assert delay_to_azimuth_1d(0.0, 0.04, FS) == pytest.approx(0.0)

    def test_known_delay_gives_expected_angle(self):
        # 想让 θ=30°：sin30=0.5 → lag = 0.5*0.04/343*16000
        expected_lag = 0.5 * 0.04 / SOUND_SPEED_MPS * FS
        assert delay_to_azimuth_1d(expected_lag, 0.04, FS) == pytest.approx(30.0, abs=0.5)

    def test_negative_delay_is_negative_angle(self):
        expected_lag = 0.5 * 0.04 / SOUND_SPEED_MPS * FS
        assert delay_to_azimuth_1d(-expected_lag, 0.04, FS) == pytest.approx(-30.0, abs=0.5)

    def test_out_of_range_delay_is_clamped(self):
        """物理不可达的时延被钳制到 ±90°，调用方须自行判不可信。"""
        assert delay_to_azimuth_1d(1000.0, 0.04, FS) == pytest.approx(90.0)
        assert delay_to_azimuth_1d(-1000.0, 0.04, FS) == pytest.approx(-90.0)

    def test_rejects_bad_params(self):
        with pytest.raises(ValueError):
            delay_to_azimuth_1d(1.0, 0.0, FS)
        with pytest.raises(ValueError):
            delay_to_azimuth_1d(1.0, 0.04, 0)


# ---------------------------------------------------------------- 几何


class TestGeometry:
    def test_linear_array_lies_on_y_axis(self):
        """方位角在 y-z 平面，阵列必须沿 y 排布才有分辨率。"""
        geo = linear_array(0.04, 4)
        ys = [m.y for m in geo.mics]
        xs = [m.x for m in geo.mics]
        assert xs == [0.0, 0.0, 0.0, 0.0]
        assert ys == pytest.approx([-0.06, -0.02, 0.02, 0.06])

    def test_max_separation(self):
        geo = linear_array(0.04, 4)
        assert geo.max_separation_m == pytest.approx(0.12, abs=1e-9)

    def test_default_calibration_is_labelled_sim(self):
        geo = linear_array(0.04, 4)
        assert geo.calibration_id.startswith("sim-")
        assert geo.verified is False
        assert "合成几何" in geo.notes

    def test_validate_flags_unverified(self):
        geo = linear_array(0.04, 4)
        problems = geo.validate()
        assert any("未标记为已实测核对" in p for p in problems)

    def test_validate_flags_duplicate_channels(self):
        geo = __import__(
            "echomeet.algorithms.doa.geometry", fromlist=["ArrayGeometry"]
        ).ArrayGeometry(
            calibration_id="t",
            channel_map_id="t",
            mics=(
                MicPosition(1, 0.0, 0.0, 0.0),
                MicPosition(1, 0.0, 0.05, 0.0),
            ),
        )
        assert any("通道号重复" in p for p in geo.validate())

    def test_roundtrip_through_json(self, tmp_path):
        geo = linear_array(0.045, 3, calibration_id="sim-roundtrip")
        path = tmp_path / "geo.json"
        save_geometry(geo, path)
        loaded = load_geometry(path)
        assert loaded.calibration_id == "sim-roundtrip"
        assert loaded.mic_count == 3
        assert loaded.mics[1].y == pytest.approx(0.0)

    def test_loading_does_not_auto_verify(self, tmp_path):
        """几何文件不会自动变成"已验证"。"""
        geo = linear_array(0.04, 2)
        path = tmp_path / "g.json"
        save_geometry(geo, path)
        assert load_geometry(path).verified is False

    def test_rejects_unknown_schema(self, tmp_path):
        path = tmp_path / "bad.json"
        path.write_text('{"schema": "other/9"}', encoding="utf-8")
        with pytest.raises(ValueError, match="schema"):
            load_geometry(path)

    def test_rejects_single_mic(self):
        with pytest.raises(ValueError, match="至少"):
            linear_array(0.04, 1)

    def test_rejects_nonpositive_spacing(self):
        with pytest.raises(ValueError, match="间距"):
            linear_array(0.0, 4)


class TestExpectedTdoaHelper:
    """验证测试夹具自身的解析真值是自洽的（防止夹具自己算错）。"""

    def test_broadside_is_zero(self):
        geo = linear_array(0.04, 4)
        assert expected_tdoa_samples(geo, 0.0, FS, 1, 4) == pytest.approx(0.0, abs=1e-9)

    def test_left_source_delays_right_mic(self):
        """声源偏左（+y）时，右侧麦（更小的 y）先收到 → lag(i=右, j=左) 为正。"""
        geo = linear_array(0.04, 4)
        # 通道 1 在 y=-0.06（右），通道 4 在 y=+0.06（左）
        lag = expected_tdoa_samples(geo, 30.0, FS, 1, 4)
        assert lag > 0  # 左麦滞后

    def test_unit_direction_is_unit_length(self):
        for az in (0, 45, -90, 179):
            assert np.linalg.norm(unit_direction(az)) == pytest.approx(1.0)
