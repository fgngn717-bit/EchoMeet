"""眼镜 HUD 模拟器（独立窗口，P0 外壳）。

- 左眼：圆形声源雷达占位（佩戴者居中箭头），不绘制任何伪造方向点。
- 右眼：字幕区仅保留布局，标注"尚未启用（V2.0 计划）"。
- 背景：P0 无摄像头输入，显示明确空状态；不使用 Unity/虚拟 3D 场景。
P1 起订阅 EventBus，与 console 共享同一 session_id 与事件。
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from echomeet.app.bootstrap import AppContext
from echomeet.ui.theme import COLORS


class RadarPlaceholder(QWidget):
    """圆形雷达占位：只画坐标系与居中的佩戴者箭头，明确无数据。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(320, 320)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        side = min(self.width(), self.height()) - 24
        rect = QRectF(
            (self.width() - side) / 2, (self.height() - side) / 2, side, side
        )
        center = rect.center()

        painter.setPen(QPen(QColor(COLORS["border"]), 2))
        painter.drawEllipse(rect)
        painter.setPen(QPen(QColor(COLORS["border"]), 1, Qt.PenStyle.DashLine))
        painter.drawEllipse(rect.adjusted(side * 0.18, side * 0.18, -side * 0.18, -side * 0.18))
        painter.drawLine(QPointF(center.x(), rect.top()), QPointF(center.x(), rect.bottom()))
        painter.drawLine(QPointF(rect.left(), center.y()), QPointF(rect.right(), center.y()))

        # 佩戴者居中箭头（朝上 = 正前方 0°）
        r = side * 0.06
        arrow = QPolygonF(
            [
                QPointF(center.x(), center.y() - r * 1.6),
                QPointF(center.x() - r, center.y() + r),
                QPointF(center.x() + r, center.y() + r),
            ]
        )
        painter.setPen(QPen(QColor(COLORS["green"]), 2))
        painter.setBrush(QColor(COLORS["green"]))
        painter.drawPolygon(arrow)

        painter.setPen(QColor(COLORS["muted"]))
        font = QFont(self.font())
        font.setPointSize(10)
        painter.setFont(font)
        painter.drawText(
            QRectF(rect.left(), rect.bottom() + 4, side, 24),
            Qt.AlignmentFlag.AlignHCenter,
            "待接入声源数据 · 无方向估计",
        )
        painter.setPen(QColor(COLORS["amber"]))
        painter.drawText(
            QRectF(rect.left(), rect.top() - 24, side, 20),
            Qt.AlignmentFlag.AlignHCenter,
            "模拟模式（占位雷达）",
        )
        painter.end()


class HudWindow(QWidget):
    def __init__(self, context: AppContext) -> None:
        super().__init__()
        self._context = context
        self.setWindowTitle("声遇 EchoMeet 眼镜模拟器（模拟模式）")
        self.setMinimumSize(960, 540)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        camera_report = next(
            (r for r in context.device_reports if r.kind == "camera"), None
        )
        camera_status = camera_report.display_status if camera_report else "NOT_VERIFIED"
        self._banner = QLabel(
            f"模拟模式 SIMULATED · 摄像头 {camera_status} · 背景为空状态（P5 接入实景）"
        )
        self._banner.setObjectName("banner")
        layout.addWidget(self._banner)

        body = QHBoxLayout()
        body.setSpacing(14)

        left = QVBoxLayout()
        left.addWidget(RadarPlaceholder(), stretch=1)
        body.addLayout(left, stretch=3)

        subtitle = QFrame()
        subtitle.setObjectName("placeholder")
        sub_layout = QVBoxLayout(subtitle)
        sub_title = QLabel("字幕区")
        sub_title.setObjectName("sectionTitle")
        sub_state = QLabel("尚未启用（V2.0 计划）\n\nP0 不实现语音识别；\n不显示任何伪造字幕。")
        sub_state.setObjectName("muted")
        sub_state.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub_layout.addWidget(sub_title)
        sub_layout.addWidget(sub_state, stretch=1)
        body.addWidget(subtitle, stretch=2)

        layout.addLayout(body, stretch=1)

        self._status = QLabel(
            f"会话：未开始 · 数据源：{context.source_mode.value} · "
            f"软件 v{context.software_version} / 协议 {context.event_schema_version}"
        )
        self._status.setObjectName("muted")
        layout.addWidget(self._status)