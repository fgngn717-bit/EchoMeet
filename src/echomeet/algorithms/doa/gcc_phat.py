"""GCC-PHAT 时延估计（P4/G3）。

算法（Knapp & Carter 1976 的相位变换加权）：

1. 两路信号各自做 FFT，得到 ``X_i(f)``、``X_j(f)``；
2. 互功率谱 ``G(f) = X_i(f) * conj(X_j(f))``；
3. 相位变换加权：``G_phat(f) = G(f) / |G(f)|``（仅保留相位，抑制混响与幅度差异）；
4. IFFT 得到广义互相关 ``r(τ)``；
5. ``r(τ)`` 峰值位置即 TDOA（以采样点计）。

实现要点（全部可离线验证，不依赖硬件）：
- 去均值 + 可选 Hann 窗，减少直流与频谱泄漏；
- 峰值抛物线插值，得到亚采样精度；
- **物理上界**：``|τ| <= d_max / c``，超界视为不可信（返回无效）；
- 峰值显著度（peak-to-sidelobe ratio）作为可靠性指标，不当作概率；
- 能量 VAD：静音帧直接判定无效，不做"看起来像方向"的猜测。

诚实性：本模块所有输出都是**几何与时延的纯数学结果**，不代表设备实测能力。
合成信号测试通过 ≠ G1 通过。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from echomeet.algorithms.doa.geometry import SOUND_SPEED_MPS

#: 有效帧的最少采样数
MIN_FRAME_SAMPLES = 64


@dataclass(frozen=True)
class TdoaResult:
    """一次 TDOA 估计结果。"""

    lag_samples: float  # 亚采样精度滞后（正 = j 相对 i 延迟）
    delay_s: float  # 换算成秒
    valid: bool
    reliability: float  # 峰值显著度（0~1，**不是概率**）
    peak_value: float  # 归一化互相关峰值
    reason: str = ""  # 无效原因（valid=False 时非空）

    @property
    def delay_us(self) -> float:
        return self.delay_s * 1e6


def _preprocess(x: np.ndarray, use_hann: bool) -> np.ndarray:
    """去均值 + 可选 Hann 窗。"""
    data = np.asarray(x, dtype=np.float64).ravel()
    if data.size == 0:
        return data
    data = data - data.mean()
    if use_hann and data.size > 1:
        data = data * np.hanning(data.size)
    return data


def gcc_phat(
    sig_a: np.ndarray,
    sig_b: np.ndarray,
    sample_rate_hz: int,
    max_lag_samples: int | None = None,
    use_hann: bool = True,
) -> TdoaResult:
    """用 GCC-PHAT 估计 ``sig_b`` 相对 ``sig_a`` 的时延。

    参数
    ----
    sig_a, sig_b : 两路等长单声道信号（形状 (N,)）
    sample_rate_hz : 采样率
    max_lag_samples : 物理上界（采样点）。为 None 时取 ``N//2``。
        实装调用方**必须**传入 ``d_max / c * fs``，避免把混响/噪声峰当成方向。
    use_hann : 是否加 Hann 窗（帧内起止突变会引入频谱泄漏）

    返回
    ----
    :class:`TdoaResult`。信号太短、能量为零、峰值越界时 ``valid=False``。

    注意
    ----
    ``lag_samples > 0`` 表示 ``sig_b`` **滞后**于 ``sig_a``（``sig_b`` 更晚收到）。
    """
    a = _preprocess(sig_a, use_hann)
    b = _preprocess(sig_b, use_hann)

    if a.size != b.size:
        return TdoaResult(0.0, 0.0, False, 0.0, 0.0, "两路信号长度不一致")
    if a.size < MIN_FRAME_SAMPLES:
        return TdoaResult(
            0.0, 0.0, False, 0.0, 0.0, f"帧过短（{a.size} < {MIN_FRAME_SAMPLES}）"
        )
    if not np.any(a) or not np.any(b):
        return TdoaResult(0.0, 0.0, False, 0.0, 0.0, "信号能量为零（静音帧）")
    if sample_rate_hz <= 0:
        raise ValueError(f"采样率必须为正：{sample_rate_hz}")

    n = a.size
    # 补零到 2N，避免 IFFT 的循环卷积把负滞后折到正滞后
    n_fft = 1 << int(math.ceil(math.log2(2 * n)))
    spec_a = np.fft.rfft(a, n=n_fft)
    spec_b = np.fft.rfft(b, n=n_fft)

    cross = spec_a * np.conj(spec_b)
    magnitude = np.abs(cross)
    # 相位变换：只保留相位。加 eps 防止静音频点除零
    cross_phat = cross / np.maximum(magnitude, 1e-12)
    corr = np.fft.irfft(cross_phat, n=n_fft)

    # 符号约定推导（务必保留，这是最容易搞反的地方）：
    # 设 sig_b[n] = sig_a[n - D]（b **滞后** D 个采样点），则
    #   G_ab(f) = A(f)·conj(B(f)) = |A|²·e^{+j2πfD}
    # 于是反变换后在 τ = -D 处出现峰值，即 corr[n_fft - D] 为峰。
    # 因为 corr[n_fft - D] 对应"滞后 D"，下面组装滞后轴时把
    #   τ>0 映射到索引 n_fft - τ，τ<=0 映射到索引 -τ，
    # 从而使 `lag_samples > 0` 表示"b 滞后于 a"。

    # irfft 输出的前半段索引 k 对应 τ=-k，后半段索引 n_fft-k 对应 τ=+k
    limit = max_lag_samples if max_lag_samples is not None else n // 2
    limit = int(max(1, min(limit, n_fft // 2 - 1)))

    # 物理可信度检查（在窗口化之前）：如果整个互相关的全局峰落在
    # 声明的物理上界之外，说明真实时延超出几何能解释的范围 —— 该帧的
    # "窗口内峰值"只是混响/噪声的伪峰，必须判无效而不是硬报一个方向。
    global_peak_index = int(np.argmax(corr))
    global_lag = (
        global_peak_index
        if global_peak_index <= n_fft // 2
        else global_peak_index - n_fft
    )
    if abs(global_lag) > limit:
        return TdoaResult(
            lag_samples=float(global_lag),
            delay_s=global_lag / sample_rate_hz,
            valid=False,
            reliability=0.0,
            peak_value=float(corr[global_peak_index]),
            reason=(
                f"全局峰值时延 |τ|={abs(global_lag)} 超出物理上界 {limit} 采样点"
                "（信号不来自所声明的几何范围）"
            ),
        )

    # 组装连续的滞后轴 [-limit, +limit]，用显式索引表避免"先切片再猜方向"。
    lags = np.arange(-limit, limit + 1)  # -limit .. 0 .. +limit
    indices = np.where(lags > 0, n_fft - np.abs(lags), np.abs(lags))
    window = corr[indices]

    peak_index = int(np.argmax(window))
    peak_value = float(window[peak_index])

    # 抛物线插值（亚采样）
    frac = 0.0
    if 0 < peak_index < window.size - 1:
        y_left = float(window[peak_index - 1])
        y_mid = float(window[peak_index])
        y_right = float(window[peak_index + 1])
        denom = y_left - 2.0 * y_mid + y_right
        if abs(denom) > 1e-12:
            frac = 0.5 * (y_left - y_right) / denom
            frac = float(np.clip(frac, -0.5, 0.5))

    lag = float(lags[peak_index]) + frac

    # 峰值显著度：峰值 / 次大值（排除主瓣附近）
    excl = max(2, int(round(0.05 * window.size)))
    masked = window.copy()
    lo = max(0, peak_index - excl)
    hi = min(masked.size, peak_index + excl + 1)
    masked[lo:hi] = -np.inf
    sidelobe = float(np.max(masked)) if np.any(np.isfinite(masked)) else 0.0
    spread = float(np.std(window))
    if spread <= 0 or not np.all(np.isfinite(window)):
        reliability = 0.0
    else:
        # 用 (peak - sidelobe)/spread 做一个稳定归一化，再映射到 0..1
        raw = (peak_value - sidelobe) / (spread + 1e-12)
        reliability = float(1.0 - math.exp(-max(raw, 0.0) / 4.0))

    # 物理上界检查：噪声/混响可能把峰值推到窗外
    physical_limit = limit
    if abs(lag) > physical_limit:
        return TdoaResult(
            lag_samples=lag,
            delay_s=lag / sample_rate_hz,
            valid=False,
            reliability=reliability,
            peak_value=peak_value,
            reason=f"时延超出物理上界（|τ|={abs(lag):.2f} > {physical_limit} 采样点）",
        )

    return TdoaResult(
        lag_samples=lag,
        delay_s=lag / sample_rate_hz,
        valid=True,
        reliability=reliability,
        peak_value=peak_value,
        reason="",
    )


def max_lag_from_geometry(
    max_separation_m: float, sample_rate_hz: int, margin: float = 1.0
) -> int:
    """由阵列最大间距算 TDOA 物理上界（采样点，向上取整并留余量）。"""
    if max_separation_m < 0:
        raise ValueError(f"间距不能为负：{max_separation_m}")
    if sample_rate_hz <= 0:
        raise ValueError(f"采样率必须为正：{sample_rate_hz}")
    samples = max_separation_m / SOUND_SPEED_MPS * sample_rate_hz * margin
    return max(1, int(math.ceil(samples)))


def delay_to_azimuth_1d(lag_samples: float, spacing_m: float, sample_rate_hz: int) -> float:
    """线性阵列（沿 y 轴排布）双麦 TDOA → 方位角（度）。

    约定：0° 正前方（+z），向左（+y）为正。
    两条麦克风分别在 y=±spacing/2，故：

    ``sin(θ) = (lag * c) / (fs * spacing)``

    其中 ``lag > 0`` 表示 +y 侧麦克风滞后（即声源偏 +y 方向…见下）。
    ``asin`` 自变量超界时钳制到 ±1（此时物理上不可达，调用方应判定不可信）。

    返回 [-90, 90]，因为线性阵列无法区分前后镜像（front-back ambiguity）。
    调用方必须据此标注：线性阵列的方位角**存在前后歧义**。
    """
    if spacing_m <= 0:
        raise ValueError(f"间距必须为正：{spacing_m}")
    if sample_rate_hz <= 0:
        raise ValueError(f"采样率必须为正：{sample_rate_hz}")
    ratio = (lag_samples / sample_rate_hz) * SOUND_SPEED_MPS / spacing_m
    ratio = float(np.clip(ratio, -1.0, 1.0))
    return math.degrees(math.asin(ratio))


def energy_vad(
    frame: np.ndarray, threshold_dbfs: float = -50.0
) -> tuple[bool, float]:
    """能量 VAD：返回 (是否有语音, RMS dBFS)。

    静音帧不应产生方向输出 —— 静音段的 GCC 峰值是纯噪声。
    """
    data = np.asarray(frame, dtype=np.float64).ravel()
    if data.size == 0:
        return False, -240.0
    rms = float(np.sqrt(np.mean(data * data)))
    if rms <= 0:
        return False, -240.0
    # 归一化到 int16 满量程比较（调用方给的是 int16 数值或 [-1,1] 浮点）
    peak_guess = float(np.max(np.abs(data)))
    if peak_guess <= 1.5:  # 视为 [-1, 1] 浮点
        rms_full_scale = rms * 32768.0
    else:
        rms_full_scale = rms
    dbfs = 20.0 * math.log10(max(rms_full_scale, 1e-12) / 32768.0)
    return dbfs >= threshold_dbfs, dbfs
