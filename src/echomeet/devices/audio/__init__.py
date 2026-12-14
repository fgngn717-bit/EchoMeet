"""音频设备适配（XVF3800 目标设备）。

- P0：端点枚举（probe.py，真实信息）。
- P1：接口预留（capture.py：AudioCapture / MultichannelRecorder + 显式拒绝的占位实现）。
- P2/G1：端点能力探测（probe.py 扩展）、多通道统计（channel_stats.py）、
  多通道录制（recorder.py）。**四路原始麦通道仍需实机实测确认**。

诚实性：``raw_channels_verified`` 只有在真实采到四路独立原始信号并确认
通道顺序/阵列前向之后才可置 True；未验证前一律 False。
"""

from echomeet.devices.audio.capture import (
    AudioCapture,
    ChannelStats,
    MultichannelRecorder,
    StubAudioCapture,
    StubMultichannelRecorder,
)
from echomeet.devices.audio.channel_stats import (
    ChannelPairStat,
    ChannelStat,
    MultichannelStats,
    compute_multichannel_stats,
    format_stats_report,
)
from echomeet.devices.audio.probe import (
    EXPECTED_CHANNEL_ROLES,
    AudioEndpointInfo,
    AudioProbe,
    enumerate_audio_inputs,
)
from echomeet.devices.audio.recorder import RecordingResult, SoundDeviceMultichannelRecorder

__all__ = [
    "EXPECTED_CHANNEL_ROLES",
    "AudioCapture",
    "AudioEndpointInfo",
    "AudioProbe",
    "ChannelPairStat",
    "ChannelStat",
    "ChannelStats",
    "MultichannelRecorder",
    "MultichannelStats",
    "RecordingResult",
    "SoundDeviceMultichannelRecorder",
    "StubAudioCapture",
    "StubMultichannelRecorder",
    "compute_multichannel_stats",
    "enumerate_audio_inputs",
    "format_stats_report",
]
