"""视频源（P5/G4）：真实摄像头 与 预录实景视频。

两条路径严格区分，**绝不混用**：

- :class:`CameraVideoSource` —— 真实摄像头。打不开就报错，不降级成占位图。
- :class:`FileVideoSource` —— 预录视频文件。UI 必须显式标注"预录素材"，
  不得让人误以为是实时画面。

设计要点：
- 取帧在**工作线程**，UI 只拿到 ``QImage`` 渲染（G4 要求）；
- 帧率可限速，丢帧/背压可观测（``VideoSourceStats``）；
- 默认**不落盘**：不录视频、不写图片。
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from enum import Enum

import numpy as np

from echomeet.core.errors import DeviceError
from echomeet.devices.camera.device import CameraDevice, _import_cv2


class VideoSourceKind(str, Enum):
    """视频来源类型（必须在 UI 上显式标注）。"""

    CAMERA = "camera"
    FILE = "file"
    NONE = "none"

    @property
    def label(self) -> str:
        return {
            VideoSourceKind.CAMERA: "实时摄像头",
            VideoSourceKind.FILE: "预录实景视频",
            VideoSourceKind.NONE: "无画面",
        }[self]


@dataclass
class VideoSourceStats:
    """视频源统计（用于可观测的丢帧/背压）。"""

    frames_captured: int = 0
    frames_delivered: int = 0
    frames_dropped: int = 0
    read_failures: int = 0
    measured_fps: float = 0.0
    last_reason: str = ""

    def describe(self) -> str:
        return (
            f"采集 {self.frames_captured} 帧，投放 {self.frames_delivered} 帧，"
            f"丢帧 {self.frames_dropped}，读取失败 {self.read_failures}；"
            f"实际 {self.measured_fps:.1f} fps"
            + (f"；最后原因：{self.last_reason}" if self.last_reason else "")
        )


class VideoSource:
    """视频源基类：在后台线程取帧，通过回调把帧交给 UI。

    **帧不进入事件总线**：``CAMERA_FRAME_REF`` 事件只携带引用元数据
    （G4 要求），像素数据不进总线，避免把大数组塞进事件流。
    """

    kind = VideoSourceKind.NONE

    def __init__(self, target_fps: float = 30.0) -> None:
        self._target_fps = max(1.0, float(target_fps))
        self._stats = VideoSourceStats()
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._frame_callback = None
        self._lock = threading.Lock()

    @property
    def stats(self) -> VideoSourceStats:
        return self._stats

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def target_fps(self) -> float:
        return self._target_fps

    def set_frame_callback(self, callback) -> None:
        """注册帧回调 ``callback(frame: np.ndarray, mono_ns: int)``。"""
        self._frame_callback = callback

    # ---- 子类实现 ----

    def _open(self) -> None:
        raise NotImplementedError

    def _read_frame(self) -> np.ndarray | None:
        raise NotImplementedError

    def _close(self) -> None:
        raise NotImplementedError

    # ---- 生命周期 ----

    def start(self) -> None:
        if self.is_running:
            return
        self._open()
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._capture_loop, name=f"echomeet-video-{self.kind.value}", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        try:
            self._close()
        except Exception:  # noqa: BLE001 - 关闭阶段不抛
            pass

    def _capture_loop(self) -> None:
        period = 1.0 / self._target_fps
        started = time.monotonic()
        delivered = 0
        next_deadline = started
        while not self._stop_event.is_set():
            frame = self._read_frame()
            now = time.monotonic()
            if frame is None:
                self._stats.read_failures += 1
                # 读失败后短暂休眠，避免空转烧 CPU
                self._stop_event.wait(0.05)
                next_deadline = time.monotonic()
                continue
            self._stats.frames_captured += 1
            # 限速：未到下一帧时刻就丢弃（不是排队，避免延迟累积）
            if now < next_deadline:
                self._stats.frames_dropped += 1
                self._stop_event.wait(min(next_deadline - now, period))
                continue
            next_deadline = now + period
            callback = self._frame_callback
            if callback is not None:
                try:
                    callback(frame, time.monotonic_ns())
                except Exception as exc:  # noqa: BLE001 - UI 回调异常不影响采集
                    with self._lock:
                        self._stats.last_reason = f"回调异常：{exc}"
            self._stats.frames_delivered += 1
            delivered += 1
            elapsed = now - started
            if elapsed > 0:
                self._stats.measured_fps = delivered / elapsed


class CameraVideoSource(VideoSource):
    """真实摄像头视频源。"""

    kind = VideoSourceKind.CAMERA

    def __init__(self, index: int = 0, target_fps: float = 30.0, backend: str = "auto") -> None:
        super().__init__(target_fps)
        self._device = CameraDevice(index=index, backend=backend)

    @property
    def device(self) -> CameraDevice:
        return self._device

    def _open(self) -> None:
        self._device.open()

    def _read_frame(self) -> np.ndarray | None:
        result = self._device.read()
        if not result.ok:
            if result.reason:
                self._stats.last_reason = result.reason
            return None
        return result.frame

    def _close(self) -> None:
        self._device.close()


class FileVideoSource(VideoSource):
    """预录实景视频源（离线素材，**不是**实时画面）。"""

    kind = VideoSourceKind.FILE

    def __init__(self, path: str, target_fps: float = 30.0, loop: bool = True) -> None:
        super().__init__(target_fps)
        self._path = path
        self._loop = loop
        self._capture = None
        self._cv2 = None

    def _open(self) -> None:
        cv2 = _import_cv2()
        if cv2 is None:
            raise DeviceError("未安装 opencv-python，无法播放预录视频")
        self._cv2 = cv2
        self._capture = cv2.VideoCapture(self._path)
        if not self._capture.isOpened():
            self._capture = None
            raise DeviceError(f"无法打开预录视频：{self._path}")

    def _read_frame(self) -> np.ndarray | None:
        if self._capture is None:
            return None
        ok, frame = self._capture.read()
        if ok and frame is not None:
            return frame
        if self._loop:
            # 循环播放：回到开头再读一次
            self._capture.set(self._cv2.CAP_PROP_POS_FRAMES, 0)
            ok, frame = self._capture.read()
            if ok and frame is not None:
                return frame
        return None

    def _close(self) -> None:
        if self._capture is not None:
            self._capture.release()
            self._capture = None
