"""音频采集与多通道录制接口（P2/G1 预留）。

接口合同：
- :class:`AudioCapture`：持续采集多通道 PCM，经 :class:`~echomeet.sources.bus.EventBus`
  发布 ``AUDIO_FRAME`` 事件（payload 携带 buffer_id，样本本体存 BufferRegistry）。
- :class:`MultichannelRecorder`：录制短 WAV 并计算每路 RMS/峰值/静音率/相关性，
  输出通道统计报告，供 `channel_map.json` 验证使用。

诚实性约束（G1 关卡）：
- 只有**实测**拿到目标设备（XVF3800）的独立原始麦通道后才允许
  ``raw_channels_verified=True``；本阶段任何实现都不得置 True。
- 具体实现属 P2；在此之前调用 ``open()`` 一律显式失败。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Mapping

from echomeet.core.errors import DeviceError
from echomeet.core.settings import AudioSettings


@dataclass(frozen=True)
class ChannelStats:
    """单通道统计（P2 实测产物）。"""

    channel_index: int
    rms: float
    peak: float
    silent_ratio: float
    correlated_with: Mapping[str, float]  # {other_channel: 相关系数}


class AudioCapture(ABC):
    """多通道音频采集接口（P2 实现，LiveSource 的音频后端）。"""

    @abstractmethod
    def open(self, settings: AudioSettings) -> None:
        """打开目标输入设备并核对通道数/采样率/格式。

        打开失败必须抛 DeviceError（中文说明），不允许静默退化为单声道
        或把单声道复制成多通道冒充四麦。
        """

    @abstractmethod
    def read_block(self) -> object:
        """阻塞读取一帧多通道样本（numpy 数组，shape=(sample, channel)）。

        返回值交给 BufferRegistry 换取 buffer_id，再封装为
        ``EventEnvelope(AUDIO_FRAME)`` 发布。
        """

    @abstractmethod
    def close(self) -> None:
        """停止并释放设备（Windows 独占模式必须可靠释放）。"""


class StubAudioCapture(AudioCapture):
    """占位实现：显式拒绝，防止误以为采集可用。"""

    def open(self, settings: AudioSettings) -> None:
        raise DeviceError(
            "音频采集尚未实现（P2/G1）：须接入 XVF3800 并实测验证 "
            "四路原始通道后方可启用；当前禁止任何 live 音频发布。"
        )

    def read_block(self) -> object:  # pragma: no cover
        raise DeviceError("音频采集未实现（P2/G1），read_block 不可用。")

    def close(self) -> None:  # pragma: no cover
        return None


class MultichannelRecorder(ABC):
    """多通道录制与通道统计接口（P2/G1 验收证据生成器）。"""

    @abstractmethod
    def record(
        self,
        seconds: float,
        device_hint: str | None = None,
    ) -> tuple[str, list[ChannelStats]]:
        """录制一段多通道音频，返回 (WAV 路径, 每通道统计列表)。

        实现要求：wav 路径指向原始未处理数据；统计必须来自真实采样；
        通道身份须按官方固件文档核对，不得自行推断通道索引。
        """


class StubMultichannelRecorder(MultichannelRecorder):
    """占位实现：显式拒绝。"""

    def record(self, seconds: float, device_hint: str | None = None):
        raise DeviceError(
            "多通道录制尚未实现（P2/G1，PENDING_HARDWARE）："
            "须接入 XVF3800 实测；内置 2ch 麦克风仅可用于管线联调，"
            "不得用于宣称四麦验证。"
        )
