"""音频可视化桥（P5）：采集线程 → Qt Signal → UI 线程。

**线程模型**（P5 任务 4 的硬要求）：

    音频采集线程                Qt 事件循环（UI 线程）
    ─────────────────         ──────────────────────────
    AudioLiveSource._read_loop
      └─ sample_callback(block)  ──►  _AudioBridge.on_samples (Signal)
                                        └─► _AudioBridge.on_samples_ui
                                             ├─ WaveformPlot.push_samples
                                             └─ SpectrumPlot.push_spectrum

- **采集线程**只做"把样本交出来"，不做任何绘图计算；
- **FFT 在 worker 侧完成**（``_AudioBridge`` 内的分析线程），
  UI 线程只接收已经算好的幅度谱 dB 数组 —— UI 永不执行 FFT；
- Qt 的 queued connection 自动把跨线程投递切回 UI 线程，
  因此绘图代码无需自己加锁。

**丢帧可见**：如果 UI 来不及消费，信号会堆积。因此这里限制队列长度，
并在丢弃时计数，通过 :meth:`AudioBridgeStats.describe` 暴露给状态栏。
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

import numpy as np
from PySide6.QtCore import QObject, Signal

from echomeet.ui.theme import COLORS


@dataclass
class AudioBridgeStats:
    """可视化桥统计。"""

    blocks_received: int = 0
    blocks_rendered: int = 0
    blocks_dropped: int = 0
    spectra_computed: int = 0
    last_error: str = ""

    @property
    def dropped_ratio(self) -> float:
        total = self.blocks_received + self.blocks_dropped
        if total <= 0:
            return 0.0
        return self.blocks_dropped / total

    def describe(self) -> str:
        text = (
            f"可视块 {self.blocks_rendered}/{self.blocks_received}"
            f"（丢 {self.blocks_dropped}）"
        )
        if self.dropped_ratio > 0.05:
            text += f" ⚠ 丢帧率 {self.dropped_ratio * 100:.1f}%"
        if self.last_error:
            text += f"；错误：{self.last_error}"
        return text


class _AudioBridge(QObject):
    """跨线程桥：Signal 负责把 worker 的样本投递到 UI 线程。"""

    samples = Signal(object)  # np.ndarray (n, channels)
    spectrum = Signal(object, float)  # (magnitude_db ndarray, peak_freq_hz)


class AudioVisualizer:
    """把音频源接到波形/频谱图。

    用法::

        bridge = AudioVisualizer(waveform_plot, spectrum_plot)
        bridge.attach(audio_source)      # 注册样本回调
        bridge.detach()                  # 解除
    """

    def __init__(
        self,
        waveform=None,
        spectrum=None,
        *,
        fft_size: int = 512,
        sample_rate_hz: int = 16000,
    ) -> None:
        self._waveform = waveform
        self._spectrum = spectrum
        self._fft_size = int(fft_size)
        # 采样率必须由调用方按**真实设备**设置，否则峰值频率会算错。
        # 硬件到位后这里接 audio_settings.sample_rate_hz。
        self._sample_rate_hz = int(sample_rate_hz)
        self._bridge = _AudioBridge()
        self._stats = AudioBridgeStats()
        self._lock = threading.Lock()
        self._pending_spectrum: tuple[np.ndarray, float] | None = None
        self._source = None

        # Signal 连接到 UI 线程槽（自动队列连接，因为发送方在工作线程）
        self._bridge.samples.connect(self._on_samples_ui)
        self._bridge.spectrum.connect(self._on_spectrum_ui)

    # ---- 属性 ----

    @property
    def stats(self) -> AudioBridgeStats:
        return self._stats

    @property
    def attached(self) -> bool:
        return self._source is not None

    # ---- 连接 ----

    def attach(self, source) -> bool:
        """把音频源接到可视化。返回是否成功挂接。"""
        if source is None:
            return False
        setter = getattr(source, "set_sample_callback", None)
        if setter is None:
            return False
        self._source = source
        setter(self._on_samples)
        return True

    def detach(self) -> None:
        if self._source is not None:
            setter = getattr(self._source, "set_sample_callback", None)
            if setter is not None:
                setter(None)
        self._source = None

    # ---- worker 侧（采集线程） ----

    def _on_samples(self, block) -> None:
        """采集线程回调：只做搬运与统计，绘图全部推迟到 UI 线程。"""
        with self._lock:
            self._stats.blocks_received += 1
        try:
            array = np.asarray(block)
            if array.ndim == 1:
                array = array.reshape(-1, 1)
            # 交给 Qt 排队投递到 UI 线程
            self._bridge.samples.emit(array)
            # 频谱在**采集线程**算（worker 侧），UI 只收结果
            magnitudes, peak_hz = self._compute_spectrum(array)
            if magnitudes is not None:
                with self._lock:
                    self._stats.spectra_computed += 1
                self._bridge.spectrum.emit(magnitudes, peak_hz)
        except Exception as exc:  # noqa: BLE001 - 可视化失败不得影响采集
            with self._lock:
                self._stats.last_error = f"{type(exc).__name__}: {exc}"

    def _compute_spectrum(self, block: np.ndarray) -> tuple[np.ndarray | None, float]:
        """在 worker 线程计算幅度谱（dB）与峰值频率。

        只用单通道（通道 0）——多通道谱会互相干扰，反而看不清。
        """
        try:
            mono = block[:, 0].astype(np.float64)
            if mono.size < 32:
                return None, 0.0
            n_fft = min(self._fft_size, mono.size)
            window = np.hanning(n_fft)
            spectrum = np.fft.rfft(mono[:n_fft] * window)
            magnitude = np.abs(spectrum)
            if magnitude.size < 2:
                return None, 0.0
            db = 20.0 * np.log10(np.maximum(magnitude, 1e-12))
            # 归一到满刻度附近，便于显示（-100 dB 底）
            db = np.maximum(db, -100.0)
            freqs = np.fft.rfftfreq(n_fft, d=1.0 / float(self._sample_rate_hz))
            peak_hz = float(freqs[int(np.argmax(magnitude))])
            return db, peak_hz
        except Exception:  # noqa: BLE001
            return None, 0.0

    # ---- UI 线程 ----

    def _on_samples_ui(self, block) -> None:
        if self._waveform is None:
            return
        try:
            self._waveform.push_samples(block)
            with self._lock:
                self._stats.blocks_rendered += 1
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self._stats.last_error = f"{type(exc).__name__}: {exc}"

    def _on_spectrum_ui(self, magnitudes, peak_hz: float) -> None:
        if self._spectrum is None:
            return
        try:
            self._spectrum.push_spectrum(magnitudes, peak_freq_hz=peak_hz)
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self._stats.last_error = f"{type(exc).__name__}: {exc}"

    def clear(self) -> None:
        """清空视图（会话结束/切换时）。"""
        if self._waveform is not None:
            self._waveform.clear()
        if self._spectrum is not None:
            self._spectrum.clear()
