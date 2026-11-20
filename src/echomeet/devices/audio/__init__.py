"""音频设备适配（XVF3800 目标设备）。

- P0：端点枚举（probe.py，真实信息）。
- P1：接口预留（capture.py：AudioCapture / MultichannelRecorder + 显式拒绝的占位实现）。
- P2/G1：通道能力验证、channel_map、多通道录制实现 —— 尚未实现。
"""

from echomeet.devices.audio.capture import (
    AudioCapture,
    ChannelStats,
    MultichannelRecorder,
    StubAudioCapture,
    StubMultichannelRecorder,
)

__all__ = [
    "AudioCapture",
    "ChannelStats",
    "MultichannelRecorder",
    "StubAudioCapture",
    "StubMultichannelRecorder",
]