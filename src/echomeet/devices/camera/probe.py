"""摄像头探测（P5/G4）。

与 P0 占位的区别：现在**真正枚举**摄像头并尝试读取一帧来验证可读性。
枚举是只读的（打开后立即释放），不需要用户额外授权；但仍**不采集、不保存**任何画面。

诚实性：
- 没有摄像头 → ``NOT_CONNECTED``，说明已尝试的索引与后端；
- 有设备但读不到画面 → ``ERROR``（被占用/全黑），**不报 READY**；
- 读到真实画面 → ``READY``，``preview_verified=True`` 只有在**真正读到帧**时置真。
"""

from __future__ import annotations

from echomeet.core.settings import CameraSettings
from echomeet.core.status import DeviceReport, DeviceState
from echomeet.devices.camera.device import enumerate_cameras


class CameraProbe:
    kind = "camera"

    def __init__(self, settings: CameraSettings, max_index: int = 4) -> None:
        self._settings = settings
        self._max_index = max_index

    def probe(self) -> DeviceReport:
        cameras, detail = enumerate_cameras(max_index=self._max_index)
        device_id = f"camera-{self._settings.index}"
        if cameras:
            chosen = next(
                (c for c in cameras if c.index == self._settings.index), cameras[0]
            )
            return DeviceReport(
                kind=self.kind,
                device_id=f"camera-{chosen.index}",
                state=DeviceState.READY,
                detail=(
                    f"可读取实景 {chosen.width}×{chosen.height}（{chosen.backend}）；"
                    "实景预览需在 HUD 中显式启动，默认不落盘"
                ),
                capabilities={
                    "preview_verified": True,
                    "width": chosen.width,
                    "height": chosen.height,
                    "backend": chosen.backend,
                },
            )
        if "无法读取画面" in detail or "全黑" in detail:
            return DeviceReport(
                kind=self.kind,
                device_id=device_id,
                state=DeviceState.ERROR,
                detail=detail,
                capabilities={"preview_verified": False},
            )
        return DeviceReport(
            kind=self.kind,
            device_id=device_id,
            state=DeviceState.NOT_FOUND,
            detail=detail,
            capabilities={"preview_verified": False},
        )
