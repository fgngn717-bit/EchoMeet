"""DOA 合成测试夹具（**合成信号，非实测**）。

本模块为 GCC-PHAT 与多麦融合提供**解析构造**的测试信号：

- 按远场平面波模型给每个麦克风施加**精确已知的分数时延**；
- 分数时延用频域相位旋转实现（`exp(-j2πfτ)`），避免整数 round 引入
  系统性量化误差 —— 这一点很关键：若用 ``np.roll`` 只能整数时延，
  测试就无法分辨"算法准"与"巧合对齐"。

**纪律（必须遵守）**：
- 这里的信号是**合成**的，用它跑通只能证明"算法在理想信号上数学正确"；
- 它**不能**证明设备实测能力、不能替代 G1，也不构成任何实测精度数字；
- 所有由此产生的报告必须带 ``sim-`` 标记。
"""

from __future__ import annotations

import math

import numpy as np

from echomeet.algorithms.doa.geometry import ArrayGeometry, SOUND_SPEED_MPS


def unit_direction(azimuth_deg: float) -> np.ndarray:
    """水平面单位方向向量 ``u = (0, sin θ, cos θ)``（阵列系）。

    约定：方位角 0° 正前（+z），向左（+y）为正。
    """
    az = math.radians(azimuth_deg)
    return np.array([0.0, math.sin(az), math.cos(az)])


def expected_tdoa_samples(
    geometry: ArrayGeometry,
    azimuth_deg: float,
    sample_rate_hz: int,
    channel_i: int,
    channel_j: int,
) -> float:
    """解析真值：``τ_ij = ((p_j - p_i) · u) / c`` 换算成采样点。

    与 ``gcc_phat`` 的约定一致：正值表示 ``j`` 滞后于 ``i``。
    """
    positions = geometry.channel_positions()
    pi = np.array(positions[channel_i], dtype=np.float64)
    pj = np.array(positions[channel_j], dtype=np.float64)
    u = unit_direction(azimuth_deg)
    return float(np.dot(pj - pi, u)) / SOUND_SPEED_MPS * sample_rate_hz


def fractional_delay(signal: np.ndarray, delay_samples: float) -> np.ndarray:
    """对信号施加**分数**采样点延迟（频域相位旋转，非整数近似）。

    ``delay_samples > 0`` 表示信号被**延后**（与 ``gcc_phat`` 的 lag 正号一致）。

    实现要点：使用 **2N 零填充** 的 FFT 做相位旋转。FFT 默认循环延拓，
    对非周期信号会在边界引入不连续，直接做 N 点相位旋转会产生系统性偏差
    （实测可达 0.6~0.8 个采样点）。零填充后线性相位旋转等价于真正的
    分数延迟 + 零填充补零，边界影响降到最低。
    """
    data = np.asarray(signal, dtype=np.float64)
    n = data.size
    if n == 0:
        return data
    if abs(delay_samples) < 1e-12:
        return data.copy()

    n_fft = 2 * n
    padded = np.zeros(n_fft, dtype=np.float64)
    padded[:n] = data
    spectrum = np.fft.rfft(padded)
    freqs = np.fft.rfftfreq(n_fft, d=1.0)
    # 延后 tau 采样点 => 频域乘 exp(-j2π f τ)
    spectrum = spectrum * np.exp(-2j * np.pi * freqs * delay_samples)
    shifted = np.fft.irfft(spectrum, n=n_fft)
    return shifted[:n]


def synth_multichannel(
    geometry: ArrayGeometry,
    azimuth_deg: float,
    sample_rate_hz: int,
    seconds: float = 0.25,
    signal_type: str = "noise",
    noise_rms: float = 150.0,
    amplitude: int = 3000,
    seed: int = 20261120,
    taper: int = 64,
) -> np.ndarray:
    """生成多通道**合成**声场（理想远场平面波 + 白噪声）。

    返回形状 ``(samples, mic_count)`` 的 ``int16`` 数组。

    信号先两端做余弦 taper，抑制分数时延的环绕伪影 —— 否则 FFT 的循环
    卷积会把尾巴绕到头部，制造假峰值。
    """
    rng = np.random.default_rng(seed)
    n = int(round(seconds * sample_rate_hz))
    if n < 256:
        raise ValueError(f"时长过短（{n} 采样点）")

    if signal_type == "noise":
        base = rng.normal(0.0, amplitude, n)
    elif signal_type == "chirp":
        t = np.arange(n) / sample_rate_hz
        base = amplitude * np.sin(2 * np.pi * (200 + 3000 * t / seconds) * t)
    elif signal_type == "tone":
        t = np.arange(n) / sample_rate_hz
        base = amplitude * np.sin(2 * np.pi * 1000.0 * t)
    else:
        raise ValueError(f"未知信号类型：{signal_type}")

    # 两端 taper，避免分数时延环绕
    taper = min(taper, n // 4)
    if taper > 0:
        ramp = 0.5 * (1 - np.cos(np.linspace(0, np.pi, taper)))
        base[:taper] *= ramp
        base[-taper:] *= ramp[::-1]

    u = unit_direction(azimuth_deg)
    out = np.zeros((n, geometry.mic_count), dtype=np.float64)
    for col, mic in enumerate(geometry.mics):
        p = np.array(mic.as_tuple(), dtype=np.float64)
        delay_samples = float(np.dot(p, u)) / SOUND_SPEED_MPS * sample_rate_hz
        out[:, col] = fractional_delay(base, delay_samples)
        out[:, col] += rng.normal(0.0, noise_rms, n)

    clipped = np.clip(out, -32768, 32767)
    return clipped.astype(np.int16)


def synth_silence(geometry: ArrayGeometry, sample_rate_hz: int, seconds: float = 0.1) -> np.ndarray:
    """全静音多通道帧（用于验证 VAD 拒绝与 unknown 输出）。"""
    n = int(round(seconds * sample_rate_hz))
    return np.zeros((n, geometry.mic_count), dtype=np.int16)
