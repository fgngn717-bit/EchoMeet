"""多通道音频统计（P2/G1）。

对每路 PCM 计算 RMS、峰值、静音率与两两相关系数，用于回答 G1 的核心问题：
"采到的到底是几路**独立**的麦克风信号，还是一路信号被复制成多路？"

诚实性约束：
- 统计只能说明"这些通道的信号长什么样"，**不能**单独证明某通道是原始麦。
  通道身份必须结合官方固件文档 + 固定方位声源测试确认。
- 相关系数接近 ±1 的通道对高度可疑：可能是复制、相位一致的同一路信号，
  或极窄波束形成的强相关输出。报告会显式标出这类通道对。
- 静音率按"绝对值低于阈值"计算；阈值默认取满量程的 0.5%（int16 下为 164）。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Mapping, Sequence

import numpy as np

#: int16 满量程
INT16_FULL_SCALE = 32768.0

#: 静音判定阈值（占满量程比例）
DEFAULT_SILENCE_THRESHOLD = 0.005


@dataclass(frozen=True)
class ChannelStat:
    """单通道统计结果。"""

    channel_index: int
    rms: float
    peak: float
    silent_ratio: float
    mean: float
    std: float

    def to_dict(self) -> dict[str, float | int]:
        return {
            "channel_index": self.channel_index,
            "rms": round(self.rms, 6),
            "peak": round(self.peak, 6),
            "silent_ratio": round(self.silent_ratio, 6),
            "mean": round(self.mean, 6),
            "std": round(self.std, 6),
        }


@dataclass(frozen=True)
class ChannelPairStat:
    """两个通道之间的相关性统计。"""

    channel_a: int
    channel_b: int
    correlation: float
    max_lag_samples: int

    @property
    def suspicious(self) -> bool:
        """是否高度可疑（近乎同一路信号）。"""
        return abs(self.correlation) >= 0.95

    def to_dict(self) -> dict[str, float | int | bool]:
        return {
            "channel_a": self.channel_a,
            "channel_b": self.channel_b,
            "correlation": round(self.correlation, 6),
            "max_lag_samples": self.max_lag_samples,
            "suspicious": self.suspicious,
        }


@dataclass(frozen=True)
class MultichannelStats:
    """一次多通道录制的完整统计。"""

    sample_rate_hz: int
    frame_count: int
    channels: tuple[ChannelStat, ...]
    pairs: tuple[ChannelPairStat, ...] = field(default_factory=tuple)

    @property
    def channel_count(self) -> int:
        return len(self.channels)

    @property
    def independent_channel_count(self) -> int:
        """粗略估计的独立通道数（把高度相关的通道归为同一组）。

        实现：以"可疑通道对"（|r| >= 0.95）为边做**连通分量**聚类，
        分量数即独立通道组数。这样"1 路复制成 6 路"得到 1（而不是把
        15 个可疑对简单相减而得到 0），"4 路独立 + 1 路复制"得到 4。

        仅作诊断参考，**不等于**"已确认四路原始麦"。
        """
        # 并查集：把可疑对合并到同一组
        parent = list(range(self.channel_count))

        def find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a: int, b: int) -> None:
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        for pair in self.pairs:
            if pair.suspicious:
                union(pair.channel_a, pair.channel_b)

        return len({find(i) for i in range(self.channel_count)})

    def suspicious_pairs(self) -> list[ChannelPairStat]:
        return [p for p in self.pairs if p.suspicious]

    def to_dict(self) -> dict[str, object]:
        return {
            "sample_rate_hz": self.sample_rate_hz,
            "frame_count": self.frame_count,
            "channel_count": self.channel_count,
            "independent_channel_count_estimate": self.independent_channel_count,
            "channels": [c.to_dict() for c in self.channels],
            "pairs": [p.to_dict() for p in self.pairs],
        }


def _to_float_array(data) -> np.ndarray:
    """把任意整数/浮点 PCM 转为 float64 数组。"""
    array = np.asarray(data)
    if array.dtype == np.int16:
        return array.astype(np.float64)
    if array.dtype == np.int32:
        return array.astype(np.float64) / 2147483648.0
    if np.issubdtype(array.dtype, np.floating):
        return array.astype(np.float64)
    return array.astype(np.float64)


def compute_channel_stat(
    channel: Sequence[float], channel_index: int, silence_threshold: float = DEFAULT_SILENCE_THRESHOLD
) -> ChannelStat:
    """计算单通道的 RMS / 峰值 / 静音率。"""
    data = _to_float_array(channel)
    if data.size == 0:
        return ChannelStat(
            channel_index=channel_index,
            rms=0.0,
            peak=0.0,
            silent_ratio=1.0,
            mean=0.0,
            std=0.0,
        )
    absolute = np.abs(data)
    return ChannelStat(
        channel_index=channel_index,
        rms=float(np.sqrt(np.mean(np.square(data)))),
        peak=float(np.max(absolute)),
        silent_ratio=float(np.mean(absolute < silence_threshold)),
        mean=float(np.mean(data)),
        std=float(np.std(data)),
    )


def compute_pair_correlation(
    channel_a: Sequence[float],
    channel_b: Sequence[float],
    index_a: int,
    index_b: int,
    max_lag_samples: int = 64,
) -> ChannelPairStat:
    """计算两通道的零延迟相关系数与"最大相关峰"对应的滞后。

    ``max_lag_samples`` 用于粗略观测两路信号的相对延迟（麦克风间距 → 时延），
    这是 G1 判断"通道是否独立、通道顺序是否合理"的重要线索。
    """
    a = _to_float_array(channel_a)
    b = _to_float_array(channel_b)
    length = min(a.size, b.size)
    if length < 2:
        return ChannelPairStat(
            channel_a=index_a, channel_b=index_b, correlation=0.0, max_lag_samples=0
        )
    a = a[:length]
    b = b[:length]

    a_centered = a - np.mean(a)
    b_centered = b - np.mean(b)
    denominator = float(np.linalg.norm(a_centered) * np.linalg.norm(b_centered))
    if denominator < 1e-12:
        # 两路都是常数（典型：全静音或直流）：相关性无定义，记 0 而不是 1。
        correlation = 0.0
    else:
        correlation = float(np.dot(a_centered, b_centered) / denominator)

    best_lag = 0
    best_value = abs(correlation)
    for lag in range(1, max_lag_samples + 1):
        if lag >= length:
            break
        head = a_centered[: length - lag]
        tail = b_centered[lag:]
        denom = float(np.linalg.norm(head) * np.linalg.norm(tail))
        if denom < 1e-12:
            continue
        value = abs(float(np.dot(head, tail) / denom))
        if value > best_value:
            best_value = value
            best_lag = lag

    return ChannelPairStat(
        channel_a=index_a,
        channel_b=index_b,
        correlation=correlation,
        max_lag_samples=best_lag,
    )


def compute_multichannel_stats(
    frames,
    sample_rate_hz: int,
    silence_threshold: float = DEFAULT_SILENCE_THRESHOLD,
    max_lag_samples: int = 64,
) -> MultichannelStats:
    """对形如 ``(frame_count, channel_count)`` 的 PCM 矩阵做完整统计。

    参数
    ----
    frames:
        numpy 数组或嵌套序列，形状 (帧数, 通道数)。
    sample_rate_hz:
        采样率（仅用于报告，不参与统计计算）。
    """
    array = np.asarray(frames)
    if array.ndim == 1:
        array = array.reshape(-1, 1)
    if array.ndim != 2:
        raise ValueError(f"frames 必须是二维 (帧, 通道)：实际维度 {array.ndim}")

    frame_count, channel_count = array.shape
    stats = [
        compute_channel_stat(array[:, ch], ch, silence_threshold) for ch in range(channel_count)
    ]

    pairs: list[ChannelPairStat] = []
    for i in range(channel_count):
        for j in range(i + 1, channel_count):
            pairs.append(
                compute_pair_correlation(
                    array[:, i], array[:, j], i, j, max_lag_samples
                )
            )

    return MultichannelStats(
        sample_rate_hz=sample_rate_hz,
        frame_count=frame_count,
        channels=tuple(stats),
        pairs=tuple(pairs),
    )


def estimate_physical_delay_us(
    max_lag_samples: int, sample_rate_hz: int, sound_speed_m_s: float = 343.0
) -> float:
    """由最大相关滞后估算等效距离（米）与时延（微秒）。

    仅作诊断参考：滞后可能来自混响、多径或算法处理延迟，不必然等于
    麦克风间距。真正的通道顺序/几何必须由固定方位声源实测确认。
    """
    if sample_rate_hz <= 0:
        raise ValueError(f"采样率必须为正：{sample_rate_hz}")
    delay_s = max_lag_samples / float(sample_rate_hz)
    return delay_s * sound_speed_m_s * 1e6


def format_stats_report(stats: MultichannelStats) -> str:
    """把统计结果格式化为中文 Markdown 片段（写入能力报告）。"""
    lines: list[str] = []
    lines.append(f"- 采样率：{stats.sample_rate_hz} Hz")
    lines.append(f"- 帧数：{stats.frame_count}，通道数：{stats.channel_count}")
    lines.append(
        f"- 独立通道数估计：{stats.independent_channel_count}（仅诊断参考，"
        "不等于已确认原始麦通道）"
    )
    lines.append("")
    lines.append("| 通道 | RMS | 峰值 | 静音率 | 均值 | 标准差 |")
    lines.append("|---|---|---|---|---|---|")
    for stat in stats.channels:
        lines.append(
            f"| {stat.channel_index} | {stat.rms:.4f} | {stat.peak:.1f} | "
            f"{stat.silent_ratio * 100:.2f}% | {stat.mean:.4f} | {stat.std:.4f} |"
        )
    lines.append("")
    lines.append("| 通道对 | 相关系数 | 最大相关滞后(样本) | 判定 |")
    lines.append("|---|---|---|---|")
    for pair in stats.pairs:
        verdict = "**高度可疑（疑似重复/同一路）**" if pair.suspicious else "正常"
        lines.append(
            f"| {pair.channel_a}-{pair.channel_b} | {pair.correlation:.4f} | "
            f"{pair.max_lag_samples} | {verdict} |"
        )
    return "\n".join(lines)


def summarize_channels(
    stats: MultichannelStats, roles: Mapping[int, str] | None = None
) -> str:
    """把统计与通道角色（已处理/原始/未知）对照输出。

    ``roles`` 的键是通道索引，值是角色描述。角色**只能**来自官方固件文档
    或实测确认，未确认的通道一律写"未确认"，不猜测。
    """
    roles = roles or {}
    lines = []
    for stat in stats.channels:
        role = roles.get(stat.channel_index, "未确认")
        lines.append(f"  通道 {stat.channel_index}：角色 {role}，RMS {stat.rms:.4f}")
    return "\n".join(lines)


def rms_dbfs(rms: float, full_scale: float = INT16_FULL_SCALE) -> float:
    """RMS 转 dBFS（低于 1e-9 时返回 -inf 对应的极小值，避免 log(0)）。"""
    if rms <= 1e-9:
        return -240.0
    return float(20.0 * math.log10(rms / full_scale))
