"""音频可视化桥测试（P5 硬件接入通路）。

这个桥是"麦克风到位 → 波形/频谱出图"的**唯一通路**，
必须被测试锁定，否则硬件接入时才发现断线。

覆盖：
- 挂接/解除（不重复注册回调）
- worker 线程 → UI 线程的跨线程投递
- FFT 在 worker 侧完成（UI 收的是现成 dB 数组）
- 空数据不产生假图形
- 错误隔离（可视化异常不得影响采集）
- 丢帧统计可见
"""

from __future__ import annotations

import os
import threading

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6", reason="PySide6 未安装，跳过 UI 测试")

from PySide6.QtWidgets import QApplication  # noqa: E402

from echomeet.ui.console.audio_bridge import (  # noqa: E402
    AudioBridgeStats,
    AudioVisualizer,
)
from echomeet.ui.widgets.plots import SpectrumPlot, WaveformPlot  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


class _FakeAudioSource:
    """模拟带 set_sample_callback 钩子的音频源。"""

    def __init__(self, channel_count: int = 4) -> None:
        self.callback = None
        self.source_id = "fake:audio"
        self.channel_count = channel_count

    def set_sample_callback(self, callback) -> None:
        self.callback = callback


class _NoHookSource:
    """没有可视化钩子的源（模拟不支持的设备）。"""

    source_id = "fake:no-hook"


class TestAttachDetach:
    def test_attach_registers_callback(self, qapp):
        source = _FakeAudioSource()
        bridge = AudioVisualizer()
        assert bridge.attach(source) is True
        assert source.callback is not None
        assert bridge.attached is True

    def test_detach_clears_callback(self, qapp):
        source = _FakeAudioSource()
        bridge = AudioVisualizer()
        bridge.attach(source)
        bridge.detach()
        assert source.callback is None
        assert bridge.attached is False

    def test_attach_none_returns_false(self, qapp):
        assert AudioVisualizer().attach(None) is False

    def test_attach_source_without_hook_returns_false(self, qapp):
        assert AudioVisualizer().attach(_NoHookSource()) is False


class TestSampleFlow:
    def test_worker_push_reaches_waveform(self, qapp):
        waveform = WaveformPlot()
        bridge = AudioVisualizer(waveform, SpectrumPlot())
        source = _FakeAudioSource()
        bridge.attach(source)

        block = (np.random.default_rng(7).standard_normal((256, 4)) * 2000).astype(
            np.int16
        )
        source.callback(block)
        qapp.processEvents()

        assert waveform.has_data() is True
        assert bridge.stats.blocks_received == 1
        assert bridge.stats.blocks_rendered == 1

    def _tone_block(self, rate: int, freq_hz: float = 1000.0, n: int = 512) -> np.ndarray:
        """按指定采样率生成正弦块（测试信号必须与桥的采样率假设一致）。"""
        t = np.arange(n) / float(rate)
        return (np.sin(2 * np.pi * freq_hz * t) * 8000).astype(np.int16).reshape(-1, 1)

    def test_spectrum_computed_on_worker_side(self, qapp):
        spectrum = SpectrumPlot()
        bridge = AudioVisualizer(WaveformPlot(), spectrum, sample_rate_hz=16000)
        source = _FakeAudioSource()
        bridge.attach(source)

        source.callback(self._tone_block(16000, 1000.0))
        qapp.processEvents()

        assert spectrum.has_data() is True
        assert bridge.stats.spectra_computed == 1
        # 1 kHz 单音 → 峰值应落在 1 kHz 附近
        assert 700 < spectrum.peak_frequency_hz < 1400

    def test_peak_frequency_scales_with_sample_rate(self, qapp):
        """采样率改变 → 峰值频率必须随之改变（硬编码采样率是真实缺陷）。"""
        def peak_for(rate: int) -> float:
            spectrum = SpectrumPlot()
            bridge = AudioVisualizer(WaveformPlot(), spectrum, sample_rate_hz=rate)
            source = _FakeAudioSource()
            bridge.attach(source)
            source.callback(self._tone_block(rate, 1000.0))
            qapp.processEvents()
            return spectrum.peak_frequency_hz

        assert 700 < peak_for(16000) < 1400
        assert 700 < peak_for(48000) < 1400

    def test_mono_block_reshaped(self, qapp):
        waveform = WaveformPlot()
        bridge = AudioVisualizer(waveform, SpectrumPlot())
        source = _FakeAudioSource(channel_count=1)
        bridge.attach(source)
        source.callback(np.zeros(128, dtype=np.int16))
        qapp.processEvents()
        assert waveform.channel_count == 1

    def test_too_short_block_yields_no_spectrum(self, qapp):
        """样本太少时不做频谱 —— 但波形仍应更新。"""
        spectrum = SpectrumPlot()
        waveform = WaveformPlot()
        bridge = AudioVisualizer(waveform, spectrum)
        source = _FakeAudioSource()
        bridge.attach(source)
        source.callback(np.zeros(8, dtype=np.int16).reshape(-1, 1))
        qapp.processEvents()
        assert spectrum.has_data() is False
        assert waveform.has_data() is True

    def test_cross_thread_delivery(self, qapp):
        """从真实工作线程推送，信号必须排队投递到 UI 线程。"""
        waveform = WaveformPlot()
        bridge = AudioVisualizer(waveform, SpectrumPlot())
        source = _FakeAudioSource()
        bridge.attach(source)

        def worker():
            block = np.zeros((256, 4), dtype=np.int16)
            for _ in range(3):
                source.callback(block)

        thread = threading.Thread(target=worker)
        thread.start()
        thread.join()
        qapp.processEvents()

        assert bridge.stats.blocks_received == 3
        assert waveform.has_data() is True

    def test_clear_resets_views(self, qapp):
        waveform = WaveformPlot()
        spectrum = SpectrumPlot()
        bridge = AudioVisualizer(waveform, spectrum)
        source = _FakeAudioSource()
        bridge.attach(source)
        source.callback(np.zeros((256, 1), dtype=np.int16))
        qapp.processEvents()
        bridge.clear()
        assert waveform.has_data() is False
        assert spectrum.has_data() is False


class TestErrorIsolation:
    def test_plot_exception_does_not_propagate_to_worker(self, qapp):
        """绘图异常不得中断采集线程 —— 这是采集稳定性的硬要求。"""

        class ExplodingPlot:
            def push_samples(self, block):
                raise RuntimeError("boom")

            def push_spectrum(self, magnitudes, *, peak_freq_hz=0.0):
                raise RuntimeError("boom")

        bridge = AudioVisualizer(ExplodingPlot(), ExplodingPlot())
        source = _FakeAudioSource()
        bridge.attach(source)

        # 不抛异常即为通过（采集线程不能被可视化拖垮）
        source.callback(np.zeros((256, 4), dtype=np.int16))
        qapp.processEvents()
        assert bridge.stats.blocks_received == 1


class TestStats:
    def test_initial_stats_zero(self):
        stats = AudioBridgeStats()
        assert stats.blocks_received == 0
        assert stats.dropped_ratio == 0.0

    def test_describe_mentions_counts(self):
        stats = AudioBridgeStats(blocks_received=10, blocks_rendered=9)
        text = stats.describe()
        assert "9/10" in text

    def test_describe_flags_high_drop(self):
        stats = AudioBridgeStats(blocks_received=100, blocks_dropped=20)
        assert "丢帧率" in stats.describe()

    def test_low_drop_not_flagged(self):
        stats = AudioBridgeStats(blocks_received=1000, blocks_dropped=1)
        assert "丢帧率" not in stats.describe()


class TestAudioSourceHook:
    def test_set_sample_callback_exists(self):
        """AudioLiveSource 必须提供可视化钩子（硬件接入的接口契约）。"""
        from echomeet.sources.audio_live import AudioLiveSource

        assert hasattr(AudioLiveSource, "set_sample_callback")

    def test_callback_defaults_to_none(self):
        from echomeet.core.settings import AudioSettings
        from echomeet.sources.audio_live import AudioLiveSource

        source = AudioLiveSource(AudioSettings())
        assert source._sample_callback is None
        source.set_sample_callback(lambda block: None)
        assert source._sample_callback is not None
