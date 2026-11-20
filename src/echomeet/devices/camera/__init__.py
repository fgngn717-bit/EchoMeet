"""摄像头适配。

- P0：占位探测（probe.py，NOT_VERIFIED）。
- P1：接口预留（stream.py：CameraStream + 显式拒绝的占位实现）。
- P5/G4：真实打开、实景预览、帧引用 —— 尚未实现。
"""

from echomeet.devices.camera.stream import CameraFrame, CameraStream, StubCameraStream

__all__ = ["CameraFrame", "CameraStream", "StubCameraStream"]