"""音频输入端点探测（P0 只读枚举，不做采集/通道验证）。

诚实性：枚举到目标设备只给 DETECTED，raw_channels_verified 恒为 False；
四路原始麦通道是否可得必须在 P2/G1 实测后才能置 True。
"""

from __future__ import annotations

from echomeet.core.settings import AudioSettings
from echomeet.core.status import DeviceReport, DeviceState


class AudioProbe:
    """基于 sounddevice/PortAudio 的输入端点探测。"""

    kind = "audio"

    def __init__(self, settings: AudioSettings) -> None:
        self._settings = settings

    def probe(self) -> DeviceReport:
        try:
            import sounddevice as sd
        except Exception as exc:  # 后端缺失/加载失败
            return DeviceReport(
                kind=self.kind,
                device_id="audio-input",
                state=DeviceState.ERROR,
                detail=f"音频后端不可用（sounddevice 加载失败：{exc}）；能力未验证",
                capabilities={"raw_channels_verified": False},
            )

        try:
            devices = sd.query_devices()
        except Exception as exc:
            return DeviceReport(
                kind=self.kind,
                device_id="audio-input",
                state=DeviceState.ERROR,
                detail=f"枚举音频设备失败：{exc}",
                capabilities={"raw_channels_verified": False},
            )

        inputs = [d for d in devices if d.get("max_input_channels", 0) > 0]
        pattern = self._settings.preferred_name_pattern.lower()
        matched = [d for d in inputs if pattern in str(d.get("name", "")).lower()]

        if matched:
            dev = matched[0]
            return DeviceReport(
                kind=self.kind,
                device_id=str(dev.get("name", "audio-input")),
                state=DeviceState.DETECTED,
                detail=(
                    f"枚举到目标设备，最大输入通道 {dev.get('max_input_channels')}，"
                    f"默认采样率 {dev.get('default_samplerate')} Hz；"
                    "原始四麦通道未验证（P2/G1，PENDING_HARDWARE）"
                ),
                capabilities={"raw_channels_verified": False},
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