"""眼镜 HUD 模拟器（独立窗口，P1）。

- 左眼：圆形声源雷达。P1 起显示**模拟**方向点（amber，明确标注
  "模拟数据"），并按事件有效期自动消失；无有效事件时保持空状态。
- 右眼：字幕区仅保留布局，标注"尚未启用（V2.0 计划）"。
- 背景：无摄像头输入，显示明确空状态；不使用 Unity/虚拟 3D 场景。
- 与科研控制台订阅同一个 EventBus，共享同一 session_id 与事件流。
"""

from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from echomeet.app.bootstrap import AppContext
from echomeet.core.events import EventEnvelope, EventType
from echomeet.ui.event_bridge import QtEventBridge
from echomeet.ui.theme import COLORS


class SimulatedRadar(QWidget):
    """圆形雷达：绘制佩戴者箭头 + 未过期的模拟方向点。

    方向点按 (azimuth_deg, expires_monotonic_ns) 缓存；绘制前用当前
    monotonic 时钟过滤过期项 —— 与总线的过期拒绝语义一致。
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(320, 320)
        self._points: list[tuple[float, int]] = []

    def add_point(self, azimuth_deg: float, expires_monotonic_ns: int | None) -> None:
        self._points.append((azimuth_deg, expires_monotonic_ns or 0))
        self._points = self._points[-16:]  # 只保留最近 16 个方向点
        self.update()

    def _visible_points(self) -> list[float]:
        now = time.monotonic_ns()
        visible = [a for a, exp in self._points if exp == 0 or exp > now]
        self._points = [(a, exp) for a, exp in self._points if exp == 0 or exp > now]
        return visible

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        side = min(self.width(), self.height()) - 24
        rect = QRectF(
            (self.width() - side) / 2, (self.height() - side) / 2, side, side
        )
        center = rect.center()
        radius = side / 2

        painter.setPen(QPen(QColor(COLORS["border"]), 2))
        painter.drawEllipse(rect)
        painter.setPen(QPen(QColor(COLORS["border"]), 1, Qt.PenStyle.DashLine))
        painter.drawEllipse(rect.adjusted(side * 0.18, side * 0.18, -side * 0.18, -side * 0.18))
        painter.drawLine(QPointF(center.x(), rect.top()), QPointF(center.x(), rect.bottom()))
        painter.drawLine(QPointF(rect.left(), center.y()), QPointF(rect.right(), center.y()))

        # 方向点：0° 正上方，向左为正（逆时针）
        for azimuth in self._visible_points():
            rad = math.radians(azimuth)
            pos = QPointF(
                center.x() + radius * 0.82 * math.sin(rad),
                center.y() - radius * 0.82 * math.cos(rad),
            )
            painter.setPen(QPen(QColor(COLORS["amber"]), 2))
            painter.setBrush(QColor(COLORS["amber"]))
            painter.drawEllipse(pos, 6.0, 6.0)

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
            "模拟方向点（simulated，非实测）",
        )
        painter.setPen(QColor(COLORS["amber"]))
        painter.drawText(
            QRectF(rect.left(), rect.top() - 24, side, 20),
            Qt.AlignmentFlag.AlignHCenter,
            "模拟模式（雷达）",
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
        self._radar = SimulatedRadar()
        left.addWidget(self._radar, stretch=1)
        body.addLayout(left, stretch=3)

        subtitle = QFrame()
        subtitle.setObjectName("placeholder")
        sub_layout = QVBoxLayout(subtitle)
        sub_title = QLabel("字幕区")
        sub_title.setObjectName("sectionTitle")
        sub_state = QLabel("尚未启用（V2.0 计划）\n\nP1 不实现语音识别；\n不显示任何伪造字幕。")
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

        # 与科研控制台订阅同一个 EventBus
        self._event_bridge = QtEventBridge(context.bus)
        self._event_bridge.event_received.connect(self._on_event)

    def _on_event(self, envelope: EventEnvelope) -> None:
        session = self._context.sessions.active
        if session is not None:
            self._status.setText(
                f"会话：{session.session_id[:8]}… · 数据源：{envelope.source_mode.value} · "
                f"软件 v{self._context.software_version} / "
                f"协议 {self._context.event_schema_version}"
            )
        if envelope.event_type is EventType.DOA_ESTIMATE and envelope.payload.valid:
            self._radar.add_point(
                envelope.payload.azimuth_deg, envelope.expires_monotonic_ns
            )

    def closeEvent(self, event) -> None:
        self._event_bridge.close()
        super().closeEvent(event)
