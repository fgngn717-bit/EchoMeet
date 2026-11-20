"""摄像头探测（P0 占位）。

P0 不打开摄像头（避免占用设备/隐私风险），因此无法断言设备存在与否，
统一返回 NOT_VERIFIED。真实打开与实景预览在 P5 实现。
"""

from __future__ import annotations

from echomeet.core.settings import CameraSettings
from echomeet.core.status import DeviceReport, DeviceState


class CameraProbe:
    kind = "camera"

    def __init__(self, settings: CameraSettings) -> None:
        self._settings = settings

    def probe(self) -> DeviceReport:
        return DeviceReport(
            kind=self.kind,
            device_id=f"camera-{self._settings.index}",
            state=DeviceState.NOT_VERIFIED,
            detail="P0 未执行摄像头打开测试；实景预览与验证属 P5（PENDING_HARDWARE）",
            capabilities={"preview_verified": False},
        )