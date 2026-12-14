"""实景背景组件（P5/G4）：摄像头或预录视频渲染到 HUD。

设计要求（G4 验收项）：
- 摄像头不可用时**提示空状态**，绝不使用伪装实景/合成画面；
- 预录视频必须在界面上**显式标注**"预录素材"（不得冒充实时）；
- 帧经 worker 线程取回，UI 只渲染（通过 QtEventBridge 的同款信号机制）。
"""

from __future__ import annotations

import time

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from echomeet.sources.video import VideoSource, VideoSourceKind
from echomeet.ui.theme import COLORS


class LiveBackground(QWidget):
    """HUD 的实景背景层。

    帧从视频源工作线程经 ``on_frame`` 信号送入 UI 线程渲染；
    未启动时显示明确空状态（不画任何伪画面）。
    """

    # 注意：纳秒时间戳是 64 位（约 3.26e13），**超出 Qt 的 int(4 字节) 范围**。
    # 因此这里两个参数都用 object，避免 OverflowError 刷屏。
    on_frame = Signal(object, object)  # (np.ndarray BGR, mono_ns: int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(320, 240)
        self._pixmap: QPixmap | None = None
        self._frame_buffer = None  # 保持对 numpy 帧的引用（QImage 不复制像素）
        self._source_kind = VideoSourceKind.NONE
        self._last_frame_ns: int = 0
        self._source: VideoSource | None = None
        self.on_frame.connect(self._render_frame)

    # ---- 视频源管理 ----

    def attach_source(self, source: VideoSource) -> None:
        """绑定视频源并启动取帧。旧源先停止。"""
        self.detach_source()
        self._source = source
        source.set_frame_callback(self._emit_frame)
        source.start()

    def detach_source(self) -> None:
        if self._source is not None:
            try:
                self._source.stop()
            except Exception:  # noqa: BLE001
                pass
            self._source = None
        self._pixmap = None
        self._source_kind = VideoSourceKind.NONE
        self.update()

    @property
    def source(self) -> VideoSource | None:
        return self._source

    @property
    def source_kind(self) -> VideoSourceKind:
        return self._source_kind if self._source is not None else VideoSourceKind.NONE

    # ---- 帧管线 ----

    def _emit_frame(self, frame, mono_ns: int) -> None:
        """工作线程回调：转成信号跨线程投递。"""
        self.on_frame.emit(frame, mono_ns)

    def _render_frame(self, frame, mono_ns: int) -> None:
        """UI 线程：BGR ndarray → QPixmap。

        ``QImage`` 构造时不复制缓冲区，因此必须**持有 ndarray 引用**，
        否则原数组被回收后 QImage 会指向已释放内存（随机花屏/崩溃）。
        """
        height, width, channels = frame.shape
        # 保留一份引用，保证 QImage 生命周期内底层内存有效
        self._frame_buffer = frame
        image = QImage(
            frame.tobytes(), width, height, channels * width, QImage.Format.Format_BGR888
        )
        # copy() 复制像素到 QPixmap 自身的存储，之后可释放 numpy 缓冲
        self._pixmap = QPixmap.fromImage(image.copy())
        self._source_kind = self._source.kind if self._source else VideoSourceKind.NONE
        self._last_frame_ns = int(mono_ns)
        self.update()

    # ---- 绘制 ----

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#101014"))
        if self._pixmap is not None:
            # 等比缩放铺满
            scaled = self._pixmap.scaled(
                self.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            x = (self.width() - scaled.width()) // 2
            y = (self.height() - scaled.height()) // 2
            painter.drawPixmap(x, y, scaled)
            # 来源标注（诚实性：预录必须显式标注）
            label = {
                VideoSourceKind.CAMERA: "实时摄像头",
                VideoSourceKind.FILE: "预录实景视频（非实时）",
            }.get(self._source_kind, "")
            if label:
                painter.setPen(QPen(QColor(COLORS["amber"])))
                painter.drawText(12, 20, label)
                if self._source_kind is VideoSourceKind.FILE:
                    painter.setPen(QPen(QColor(COLORS["amber"])))
                    painter.drawText(12, 40, "（左上角标注常驻，防误认实时）")
        else:
            painter.setPen(QColor(COLORS["muted"]))
            painter.drawText(
                self.rect(),
                Qt.AlignmentFlag.AlignCenter,
                "无实景画面（未启动视频源）\n"
                "摄像头不可用时保持此空状态，不使用伪装实景",
            )
        painter.end()

    def stop(self) -> None:
        self.detach_source()
