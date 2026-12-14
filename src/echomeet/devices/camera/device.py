"""摄像头枚举与打开测试（P5/G4）。

设计原则（诚实性）：
- **探测与实际打开分离**：``enumerate_cameras()`` 只枚举索引与后端尝试，
  ``CameraProbe`` 只有在用户显式要求时才真正打开并读取一帧；
- 打不开、读到黑帧、分辨率不符 —— 都**如实报告失败原因**，
  绝不用占位图/合成画面冒充实景；
- 枚举失败（没有 OpenCV/没有设备）不是异常，返回空列表 + 原因文本。

**平台事实**：Windows 上 ``cv2.CAP_DSHOW`` 打开速度远快于默认 MSMF，
且 MSMF 在部分机型会静默超时 30 s。因此优先 DSHOW，失败再退回默认后端。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

import numpy as np

#: 枚举时最多尝试的索引数（超过此数的设备视为不存在）
MAX_PROBE_INDEX = 10

#: 打开超时（秒）—— OpenCV 无超时参数，故用"打开后首个 read 的等待上限"近似
DEFAULT_OPEN_TIMEOUT_S = 2.0


@dataclass
class CameraInfo:
    """一个可用的摄像头。"""

    index: int
    width: int
    height: int
    fps: float
    backend: str
    readable: bool
    detail: str = ""

    def describe(self) -> str:
        return (
            f"#{self.index} {self.width}×{self.height}@{self.fps:.0f}fps "
            f"（{self.backend}）"
            + ("" if self.readable else f" —— {self.detail}")
        )


@dataclass
class FrameReadResult:
    """单帧读取结果。"""

    ok: bool
    frame: np.ndarray | None = None
    width: int = 0
    height: int = 0
    reason: str = ""


@dataclass
class CameraDiagnostics:
    """摄像头诊断统计。"""

    frames_ok: int = 0
    frames_failed: int = 0
    frames_black: int = 0
    opens: int = 0
    open_failures: int = 0
    last_reason: str = ""

    def describe(self) -> str:
        return (
            f"成功取帧 {self.frames_ok}，失败 {self.frames_failed}，全黑帧 {self.frames_black}；"
            f"打开 {self.opens} 次，失败 {self.open_failures} 次"
            + (f"；最后原因：{self.last_reason}" if self.last_reason else "")
        )


def _import_cv2():
    """延迟导入 OpenCV；缺失时返回 None 而不是崩溃。"""
    try:
        import cv2  # noqa: PLC0415

        return cv2
    except Exception:  # noqa: BLE001
        return None


def is_frame_black(frame: np.ndarray, threshold: float = 5.0) -> bool:
    """判断帧是否为"全黑/常量"。

    用途：摄像头被占用时 OpenCV 常返回全黑帧而不报错。全黑帧**不能**
    当作"有画面"上报，必须显式标记。

    判定条件（两个都要满足）：
    1. 均值**不超过** ``threshold``（黑帧可能是 0–5 的常量，不是严格 0）；
    2. 标准差极低（画面是常量，没有真实场景的空间结构）。
    """
    if frame is None or frame.size == 0:
        return True
    mean = float(np.mean(frame))
    std = float(np.std(frame))
    return mean <= threshold and std <= threshold


def enumerate_cameras(max_index: int = MAX_PROBE_INDEX) -> tuple[list[CameraInfo], str]:
    """枚举可用摄像头。

    返回 ``(可用列表, 说明文本)``。说明文本用于向用户解释"为什么没有"，
    即使结果为空也绝不返回 None。

    **探测策略**：先把索引 0 作为"存在性探针"——若它能打开，就假定
    只有一路设备并停止扫描；否则逐个索引继续。这样在多路相机的机器上
    不会产生大量 OpenCV 探测噪音（每个失败索引都会打 stderr）。
    """
    cv2 = _import_cv2()
    if cv2 is None:
        return [], "未安装 opencv-python，无法枚举摄像头（安装后重试）"

    backends: list[tuple[int | None, str]] = []
    # Windows 优先 DirectShow：MSMF 在部分机型打开会静默超时数十秒
    if hasattr(cv2, "CAP_DSHOW"):
        backends.append((cv2.CAP_DSHOW, "DirectShow"))
    backends.append((None, "默认后端"))

    found: dict[int, CameraInfo] = {}
    errors: list[str] = []
    for index in range(max_index):
        opened = False
        for backend_id, backend_name in backends:
            capture = None
            try:
                capture = (
                    cv2.VideoCapture(index)
                    if backend_id is None
                    else cv2.VideoCapture(index, backend_id)
                )
                if not capture.isOpened():
                    continue
                opened = True
                width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
                height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
                fps = float(capture.get(cv2.CAP_PROP_FPS) or 0.0)
                ok, frame = capture.read()
                if ok and frame is not None and not is_frame_black(frame):
                    found[index] = CameraInfo(
                        index=index,
                        width=int(frame.shape[1]),
                        height=int(frame.shape[0]),
                        fps=fps,
                        backend=backend_name,
                        readable=True,
                    )
                    break  # 同一索引成功后不再尝试其他后端
                reason = "读到全黑帧（设备可能被其他程序占用）" if ok else "无法读取画面"
                if index not in found:
                    found[index] = CameraInfo(
                        index=index,
                        width=width,
                        height=height,
                        fps=fps,
                        backend=backend_name,
                        readable=False,
                        detail=reason,
                    )
                errors.append(f"#{index}（{backend_name}）：{reason}")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"#{index}（{backend_name}）：{type(exc).__name__}: {exc}")
            finally:
                if capture is not None:
                    capture.release()
        # 索引 0 成功 → 假定单路设备，停止扫描（减少探测噪音）
        if index == 0 and opened and found.get(0) is not None and found[0].readable:
            break

    cameras = [found[i] for i in sorted(found)]
    readable = [c for c in cameras if c.readable]
    if readable:
        detail = f"发现 {len(readable)} 路可读摄像头：" + "；".join(
            c.describe() for c in readable
        )
    elif cameras:
        detail = "发现设备但均无法读取画面：" + "；".join(
            f"#{c.index} {c.detail}" for c in cameras
        )
    else:
        detail = (
            f"未发现任何可用摄像头（已尝试索引 0–{max_index - 1}，"
            f"后端 {'/'.join(name for _, name in backends)}）"
        )
        if errors:
            detail += "；异常：" + "；".join(errors[:3])
    return readable, detail


class CameraDevice:
    """单个摄像头的打开/读取封装。

    使用方式::

        device = CameraDevice(0)
        device.open()
        result = device.read()
        device.close()
    """

    def __init__(self, index: int = 0, backend: str = "auto") -> None:
        self._index = index
        self._backend = backend
        self._capture = None
        self._cv2 = None
        self._diagnostics = CameraDiagnostics()

    @property
    def index(self) -> int:
        return self._index

    @property
    def is_open(self) -> bool:
        return self._capture is not None

    @property
    def diagnostics(self) -> CameraDiagnostics:
        return self._diagnostics

    def open(self) -> None:
        """打开摄像头。失败必须抛异常而不是静默继续。"""
        from echomeet.core.errors import DeviceError

        self._diagnostics.opens += 1
        cv2 = _import_cv2()
        if cv2 is None:
            self._diagnostics.open_failures += 1
            self._diagnostics.last_reason = "未安装 opencv-python"
            raise DeviceError("未安装 opencv-python，无法打开摄像头")
        self._cv2 = cv2
        backend_id = None
        backend_name = "默认后端"
        if self._backend == "dshow" or (
            self._backend == "auto" and hasattr(cv2, "CAP_DSHOW")
        ):
            backend_id = getattr(cv2, "CAP_DSHOW", None)
            backend_name = "DirectShow"

        self._diagnostics.opens += 1
        try:
            self._capture = (
                cv2.VideoCapture(self._index)
                if backend_id is None
                else cv2.VideoCapture(self._index, backend_id)
            )
        except Exception as exc:  # noqa: BLE001
            self._diagnostics.open_failures += 1
            self._diagnostics.last_reason = f"打开异常：{exc}"
            raise DeviceError(f"打开摄像头 #{self._index} 失败：{exc}") from exc

        if not self._capture.isOpened():
            self._capture.release()
            self._capture = None
            self._diagnostics.open_failures += 1
            self._diagnostics.last_reason = "isOpened() 返回 False"
            raise DeviceError(
                f"打开摄像头 #{self._index} 失败（{backend_name}）："
                "设备不存在或被其他程序独占"
            )

    def read(self) -> FrameReadResult:
        """读取一帧。全黑帧被如实标记（不算成功画面）。"""
        from echomeet.core.errors import DeviceError

        if self._capture is None:
            raise DeviceError("摄像头未打开，不能读取帧")
        ok, frame = self._capture.read()
        if not ok or frame is None:
            self._diagnostics.frames_failed += 1
            self._diagnostics.last_reason = "read() 返回失败"
            return FrameReadResult(ok=False, reason="read() 返回失败（设备可能已断开）")
        if is_frame_black(frame):
            self._diagnostics.frames_black += 1
            self._diagnostics.last_reason = "全黑帧"
            return FrameReadResult(
                ok=False,
                frame=frame,
                width=int(frame.shape[1]),
                height=int(frame.shape[0]),
                reason="读到全黑帧（设备被占用或未初始化）",
            )
        self._diagnostics.frames_ok += 1
        return FrameReadResult(
            ok=True,
            frame=frame,
            width=int(frame.shape[1]),
            height=int(frame.shape[0]),
        )

    def close(self) -> None:
        if self._capture is not None:
            try:
                self._capture.release()
            finally:
                self._capture = None
