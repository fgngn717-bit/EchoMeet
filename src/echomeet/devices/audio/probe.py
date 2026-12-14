"""音频输入端点探测（P0 只读枚举；P2 扩展为能力探测）。

诚实性约束：
- 枚举到目标设备只给 DETECTED，raw_channels_verified 恒为 False；
- 四路原始麦通道是否可得必须在 P2/G1 **实测**后才能置 True；
- 官方事实（2026-11 核对 Seeed FAQ）：16 kHz 六通道固件经 USB 提供
  Ch0 Conference（处理后）、Ch1 ASR（处理后）两路输出；旧版六通道
  档位的原始麦映射在 Ch3–Ch6（1 基）。**通道身份必须现场实测确认**，
  本模块给出的"预期角色"只是待验证假设，不是已验证事实。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from echomeet.core.settings import AudioSettings
from echomeet.core.status import DeviceReport, DeviceState

#: 官方 6 通道固件的预期通道角色（1 基，待 G1 实测确认的假设）。
#: 依据：Seeed XVF3800 USB FAQ（Ch0/Ch1 为处理后输出；旧 6 通道档位
#: 的原始麦在 Ch3–Ch6）。**此表不代表当前固件的真实路由。**
EXPECTED_CHANNEL_ROLES: dict[int, str] = {
    1: "processed/conference（处理后输出，官方 Ch0）",
    2: "processed/asr（处理后输出，官方 Ch1）",
    3: "raw-mic?（旧 6 通道档位 Ch3，待实测确认）",
    4: "raw-mic?（旧 6 通道档位 Ch4，待实测确认）",
    5: "raw-mic?（旧 6 通道档位 Ch5，待实测确认）",
    6: "raw-mic?（旧 6 通道档位 Ch6，待实测确认）",
}


@dataclass(frozen=True)
class AudioEndpointInfo:
    """一个输入端点的完整信息。"""

    index: int
    name: str
    device_id: str
    host_api: str
    max_input_channels: int
    default_samplerate: int
    capabilities: dict[str, object] = field(default_factory=dict)


def enumerate_audio_inputs() -> list[AudioEndpointInfo]:
    """枚举系统全部音频输入端点。

    sounddevice 缺失/失败时返回空列表（调用方决定如何报错）。
    """
    try:
        import sounddevice as sd
    except Exception:
        return []

    try:
        devices = sd.query_devices()
        host_apis = sd.query_hostapis()
    except Exception:
        return []

    inputs: list[AudioEndpointInfo] = []
    for index, dev in enumerate(devices):
        max_in = int(dev.get("max_input_channels", 0) or 0)
        if max_in <= 0:
            continue
        host_api_index = int(dev.get("hostapi", 0) or 0)
        host_api_name = ""
        if 0 <= host_api_index < len(host_apis):
            host_api_name = str(host_apis[host_api_index].get("name", ""))
        inputs.append(
            AudioEndpointInfo(
                index=index,
                name=str(dev.get("name", f"device-{index}")),
                device_id=f"portaudio-{index}",
                host_api=host_api_name,
                max_input_channels=max_in,
                default_samplerate=int(round(float(dev.get("default_samplerate", 0) or 0))),
                capabilities={
                    "raw_channels_verified": False,  # 枚举不构成能力验证
                },
            )
        )
    return inputs


class AudioProbe:
    """基于 sounddevice/PortAudio 的输入端点探测。"""

    kind = "audio"

    def __init__(self, settings: AudioSettings) -> None:
        self._settings = settings

    def probe(self) -> DeviceReport:
        inputs = enumerate_audio_inputs()
        if not inputs:
            # 区分"后端不可用"与"后端可用但没有输入设备"
            try:
                import sounddevice  # noqa: F401
            except Exception as exc:
                return DeviceReport(
                    kind=self.kind,
                    device_id="audio-input",
                    state=DeviceState.ERROR,
                    detail=f"音频后端不可用（sounddevice 加载失败：{exc}）；能力未验证",
                    capabilities={"raw_channels_verified": False},
                )
            return DeviceReport(
                kind=self.kind,
                device_id="audio-input",
                state=DeviceState.NOT_FOUND,
                detail="系统未枚举到任何音频输入端点",
                capabilities={"raw_channels_verified": False},
            )

        pattern = self._settings.preferred_name_pattern.lower()
        matched = [i for i in inputs if pattern in i.name.lower()]

        if matched:
            dev = matched[0]
            return DeviceReport(
                kind=self.kind,
                device_id=dev.name,
                state=DeviceState.DETECTED,
                detail=(
                    f"枚举到目标设备，最大输入通道 {dev.max_input_channels}，"
                    f"默认采样率 {dev.default_samplerate} Hz（{dev.host_api}）；"
                    "原始四麦通道未验证（P2/G1，PENDING_HARDWARE）"
                ),
                capabilities={
                    "raw_channels_verified": False,
                    "max_input_channels": dev.max_input_channels,
                },
            )

        return DeviceReport(
            kind=self.kind,
            device_id="audio-input",
            state=DeviceState.NOT_FOUND,
            detail=(
                f"未发现名称含 '{self._settings.preferred_name_pattern}' 的输入设备；"
                f"当前系统共 {len(inputs)} 个音频输入端点"
            ),
            capabilities={"raw_channels_verified": False},
        )
