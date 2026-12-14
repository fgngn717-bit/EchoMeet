"""多通道音频统计测试（P2/G1）。

核心目的：确保统计工具能**识别出"一路信号复制成多路"的伪多麦数据**，
并保证报告不会把"采到 N 路"夸大成"已确认 N 路原始麦"。
"""

from __future__ import annotations

import numpy as np
import pytest

from echomeet.devices.audio.channel_stats import (
    DEFAULT_SILENCE_THRESHOLD,
    rms_dbfs,
    compute_channel_stat,
    compute_multichannel_stats,
    compute_pair_correlation,
    estimate_physical_delay_us,
    format_stats_report,
    summarize_channels,
)

SAMPLE_RATE = 16000


def _sine(freq: float, seconds: float = 0.5, amplitude: float = 0.3) -> np.ndarray:
    t = np.arange(int(SAMPLE_RATE * seconds)) / SAMPLE_RATE
    return amplitude * np.sin(2 * np.pi * freq * t)


class TestChannelStat:
    def test_rms_of_known_sine(self):
        # 正弦波 RMS = 幅度 / sqrt(2)
        stat = compute_channel_stat(_sine(440.0, amplitude=0.5), 0)
        assert stat.rms == pytest.approx(0.5 / np.sqrt(2), rel=1e-3)
        assert stat.peak == pytest.approx(0.5, rel=1e-3)

    def test_silent_channel_has_full_silent_ratio(self):
        stat = compute_channel_stat(np.zeros(1000), 0)
        assert stat.rms == 0.0
        assert stat.peak == 0.0
        assert stat.silent_ratio == 1.0

    def test_silence_threshold_respected(self):
        below = np.full(1000, DEFAULT_SILENCE_THRESHOLD * 0.5)
        above = np.full(1000, DEFAULT_SILENCE_THRESHOLD * 10)
        assert compute_channel_stat(below, 0).silent_ratio == 1.0
        assert compute_channel_stat(above, 0).silent_ratio == 0.0

    def test_int16_input_handled(self):
        data = (np.sin(np.linspace(0, 20, 1000)) * 1000).astype(np.int16)
        stat = compute_channel_stat(data, 3)
        assert stat.channel_index == 3
        assert stat.rms > 100

    def test_empty_channel_is_reported_as_silent_not_crash(self):
        stat = compute_channel_stat([], 0)
        assert stat.rms == 0.0
        assert stat.silent_ratio == 1.0


class TestPairCorrelation:
    def test_identical_channels_are_highly_correlated(self):
        signal = _sine(440.0)
        pair = compute_pair_correlation(signal, signal, 0, 1)
        assert pair.correlation == pytest.approx(1.0, abs=1e-9)
        assert pair.suspicious is True

    def test_inverted_channel_flagged_suspicious(self):
        signal = _sine(440.0)
        pair = compute_pair_correlation(signal, -signal, 0, 1)
        assert pair.correlation == pytest.approx(-1.0, abs=1e-9)
        assert pair.suspicious is True

    def test_independent_noise_is_not_suspicious(self):
        rng = np.random.default_rng(7)
        a = rng.normal(0, 0.1, 8000)
        b = rng.normal(0, 0.1, 8000)
        pair = compute_pair_correlation(a, b, 0, 1)
        assert abs(pair.correlation) < 0.1
        assert pair.suspicious is False

    def test_delay_detected_via_max_lag(self):
        """把 b 相对 a 延迟 8 个样本，最大相关滞后应为 8。"""
        rng = np.random.default_rng(11)
        a = rng.normal(0, 0.1, 4096)
        b = np.concatenate([np.zeros(8), a[:-8]])
        pair = compute_pair_correlation(a, b, 0, 1, max_lag_samples=32)
        assert pair.max_lag_samples == 8

    def test_constant_channels_give_zero_correlation_not_high(self):
        """全静音/直流通道相关性无定义，必须记 0，不得误判为 1。"""
        pair = compute_pair_correlation(np.zeros(100), np.zeros(100), 0, 1)
        assert pair.correlation == 0.0
        assert pair.suspicious is False

    def test_too_short_inputs_are_safe(self):
        pair = compute_pair_correlation([1.0], [2.0], 0, 1)
        assert pair.correlation == 0.0


class TestMultichannelStats:
    def test_four_independent_channels(self):
        rng = np.random.default_rng(3)
        data = rng.normal(0, 0.1, (8000, 4))
        stats = compute_multichannel_stats(data, SAMPLE_RATE)
        assert stats.channel_count == 4
        assert stats.frame_count == 8000
        assert stats.suspicious_pairs() == []
        assert stats.independent_channel_count == 4

    def test_duplicated_channel_lowers_independent_estimate(self):
        """把第 0 路复制成第 4 路：独立通道估计必须降到 4（而不是 5）。"""
        rng = np.random.default_rng(5)
        base = rng.normal(0, 0.1, (8000, 4))
        data = np.concatenate([base, base[:, :1]], axis=1)
        stats = compute_multichannel_stats(data, SAMPLE_RATE)
        assert stats.channel_count == 5
        assert stats.independent_channel_count == 4
        assert any(p.suspicious and {p.channel_a, p.channel_b} == {0, 4} for p in stats.pairs)

    def test_mono_copy_pretending_to_be_multichannel_is_caught(self):
        """最常见的造假方式：1 路复制成 6 路。独立通道估计应为 1。"""
        mono = _sine(300.0)[:, None]
        fake = np.repeat(mono, 6, axis=1)
        stats = compute_multichannel_stats(fake, SAMPLE_RATE)
        assert stats.channel_count == 6
        assert stats.independent_channel_count == 1
        assert len(stats.suspicious_pairs()) == 15  # C(6,2)

    def test_one_dimensional_input_treated_as_single_channel(self):
        stats = compute_multichannel_stats(_sine(440.0), SAMPLE_RATE)
        assert stats.channel_count == 1
        assert stats.pairs == ()

    def test_rejects_three_dimensional_input(self):
        with pytest.raises(ValueError, match="二维"):
            compute_multichannel_stats(np.zeros((10, 4, 2)), SAMPLE_RATE)

    def test_to_dict_is_json_serialisable(self):
        import json

        rng = np.random.default_rng(9)
        stats = compute_multichannel_stats(rng.normal(0, 0.1, (1000, 3)), SAMPLE_RATE)
        json.dumps(stats.to_dict(), ensure_ascii=False)  # 不抛异常即通过


class TestHonestyWording:
    def test_report_disclaims_raw_channel_confirmation(self):
        rng = np.random.default_rng(1)
        stats = compute_multichannel_stats(rng.normal(0, 0.1, (1000, 4)), SAMPLE_RATE)
        report = format_stats_report(stats)
        assert "不等于已确认原始麦通道" in report

    def test_report_marks_suspicious_pairs(self):
        mono = _sine(400.0)[:, None]
        stats = compute_multichannel_stats(np.repeat(mono, 2, axis=1), SAMPLE_RATE)
        report = format_stats_report(stats)
        assert "高度可疑" in report

    def test_summarize_unconfirmed_channels_explicit(self):
        rng = np.random.default_rng(2)
        stats = compute_multichannel_stats(rng.normal(0, 0.1, (500, 3)), SAMPLE_RATE)
        text = summarize_channels(stats)
        assert text.count("未确认") == 3

    def test_summarize_uses_provided_roles(self):
        rng = np.random.default_rng(2)
        stats = compute_multichannel_stats(rng.normal(0, 0.1, (500, 2)), SAMPLE_RATE)
        text = summarize_channels(stats, {0: "processed/conference", 1: "processed/asr"})
        assert "processed/conference" in text
        assert "processed/asr" in text


class TestHelpers:
    def test_rms_dbfs_of_full_scale(self):
        assert rms_dbfs(32768.0) == pytest.approx(0.0, abs=1e-6)

    def test_rms_dbfs_of_zero_is_finite_floor(self):
        assert rms_dbfs(0.0) == -240.0

    def test_physical_delay_estimate(self):
        # 16 kHz 下 16 个样本 = 1 ms = 0.343 m
        distance_um = estimate_physical_delay_us(16, 16000)
        assert distance_um / 1e6 == pytest.approx(0.343, abs=0.001)

    def test_physical_delay_rejects_bad_rate(self):
        with pytest.raises(ValueError, match="采样率"):
            estimate_physical_delay_us(1, 0)
