"""摄像头流接口（P5/G4 预留）。

接口合同：
- :class:`CameraStream`：打开相机读取帧，经 BufferRegistry 封装为
  ``CAMERA_FRAME_REF`` 事件（payload 只带 buffer_id/尺寸/格式）。
- 帧到达到达时刻必须打主机单调时钟；设备时间域单独标注
  （``TimeDomain.DEVICE_CAMERA``），P6 才做偏移估计。

诚实性约束：HUD 背景只能是真实摄像头或实拍视频；摄像头不可用时
显示明确空状态，不得用合成画面冒充实景。实现属 P5。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from echomeet.core.errors import DeviceError
from echomeet.core.settings import CameraSettings


@dataclass(frozen=True)
class CameraFrame:
    """一帧图像的轻量引用（像素本体存 BufferRegistry）。"""

    buffer_id: str
    frame_index: int
    width: int
    height: int
    pixel_format: str
    monotonic_ns: int


class CameraStream(ABC):
    """相机帧流接口（P5 实现）。"""

    @abstractmethod
    def open(self, settings: CameraSettings) -> None:
        """打开相机（失败显式报错；不可用时上层显示空状态而非伪装实景）。"""

    @abstractmethod
    def read_frame(self) -> CameraFrame | None:
        """读取下一帧；无新帧返回 None。"""

    @abstractmethod
    def close(self) -> None:
        """释放相机。"""


class StubCameraStream(CameraStream):
    """占位实现：显式拒绝。"""

    def open(self, settings: CameraSettings) -> None:
        raise DeviceError("摄像头流尚未实现（P5/G4，PENDING_HARDWARE）。")

    def read_frame(self) -> CameraFrame | None:  # pragma: no cover
        raise DeviceError("摄像头流未实现（P5/G4）。")

    def close(self) -> None:  # pragma: no cover
        return None
