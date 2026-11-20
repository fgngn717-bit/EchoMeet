"""串口枚举探测（P0 只读，不打开串口、不写入任何设备配置）。

枚举到 COM 口不等于 WT901C 已连接；只有用户在配置中指定端口且该端口存在时
才给 DETECTED（仍属未验证）。协议解析与姿态验证在 P3/G2。
"""

from __future__ import annotations

from echomeet.core.settings import ImuSettings
from echomeet.core.status import DeviceReport, DeviceState


class ImuProbe:
    kind = "imu"

    def __init__(self, settings: ImuSettings) -> None:
        self._settings = settings

    def probe(self) -> DeviceReport:
        try:
            from serial.tools import list_ports
        except Exception as exc:
            return DeviceReport(
                kind=self.kind,
                device_id="wt901c-ttl",
                state=DeviceState.ERROR,
                detail=f"pyserial 不可用：{exc}",
            )

        try:
            ports = list(list_ports.comports())
        except Exception as exc:
            return DeviceReport(
                kind=self.kind,
                device_id="wt901c-ttl",
                state=DeviceState.ERROR,
                detail=f"枚举串口失败：{exc}",
            )

        port_names = [p.device for p in ports]
        ports_desc = "、".join(port_names) if port_names else "无"
        configured = self._settings.port.strip()

        if configured and configured in port_names:
            return DeviceReport(
                kind=self.kind,
                device_id="wt901c-ttl",
                state=DeviceState.DETECTED,
                detail=(
                    f"配置端口 {configured} 存在（可用串口：{ports_desc}）；"
                    "设备身份与姿态输出未验证（P3/G2，PENDING_HARDWARE）"
                ),
                capabilities={"pose_stream_verified": False},
            )

        return DeviceReport(
            kind=self.kind,
            device_id="wt901c-ttl",
            state=DeviceState.NOT_FOUND,
            detail=(
                f"未配置或未发现 IMU 串口（当前可用串口：{ports_desc}）；"
                "WT901C 接入与验证属 P3/G2"
            ),
            capabilities={"pose_stream_verified": False},
        )