"""眼镜 HUD 模拟器（独立窗口，P1 建立 / P5 接入实景）。

- 背景（P5）：真实摄像头或预录实景视频；**不可用时显示空状态**，
  绝不使用伪装实景。预录素材在画面上常驻"非实时"标注。
- 左眼：圆形声源雷达。显示方向点并按事件有效期自动消失；
  点颜色区分来源模式（simulated=amber，live=green，replay=blue）。
- 右眼：显示实时中文识别字幕和来源。
- 与科研控制台订阅同一个 EventBus，共享同一 session_id 与事件流。
"""

from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from echomeet.app.bootstrap import AppContext
from echomeet.core.angles import circular_distance
from echomeet.core.events import CoordinateFrame, EventEnvelope, EventType, CameraPayload
from echomeet.core.timebase import now_utc
from echomeet.core.status import SourceMode
from echomeet.sources.video import CameraVideoSource, FileVideoSource, VideoSourceKind
from echomeet.ui.event_bridge import QtEventBridge
from echomeet.ui.hud.background import LiveBackground
from echomeet.ui.theme import COLORS

#: 不同来源模式的方向点颜色（诚实性：模拟/回放/实时必须可区分）
_MODE_COLORS = {
    SourceMode.SIMULATED: COLORS["amber"],
    SourceMode.REPLAY: COLORS["blue"],
    SourceMode.LIVE: COLORS["green"],
}

_MODE_LABELS = {
    SourceMode.SIMULATED: "模拟数据（simulated）",
    SourceMode.REPLAY: "回放数据（replay）",
    SourceMode.LIVE: "实时数据（live）",
}

_FRAME_LABELS = {
    "array": "数组系（未补偿头动）",
    "head": "头系（随头转动）",
    "world_relative": "局部参考系（头动补偿，非绝对方位）",
    "world": "世界系（相对标定参考）",
}


def _frame_label(frame: str) -> str:
    """坐标系的可读标签（未知坐标系如实返回原值，不猜测）。"""
    return _FRAME_LABELS.get(str(frame), str(frame))


class SimulatedRadar(QWidget):
    """圆形雷达：绘制佩戴者箭头 + 未过期的方向点。

    方向点按 (azimuth_deg, expires_monotonic_ns, 颜色) 缓存；绘制前用当前
    monotonic 时钟过滤过期项 —— 与总线的过期拒绝语义一致。
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(320, 320)
        self._points: list[tuple[float, int, str]] = []

    def add_point(
        self,
        azimuth_deg: float,
        expires_monotonic_ns: int | None,
        color: str | None = None,
    ) -> None:
        self._points.append((azimuth_deg, expires_monotonic_ns or 0, color or COLORS["amber"]))
        self._points = self._points[-16:]  # 只保留最近 16 个方向点
        self.update()

    def clear_points(self) -> None:
        """清空全部方向点（回放跳转时调用，避免残留旧时刻方位）。"""
        self._points.clear()
        self.update()

    def _visible_points(self) -> list[tuple[float, str]]:
        now = time.monotonic_ns()
        visible = [(a, c) for a, exp, c in self._points if exp == 0 or exp > now]
        self._points = [(a, exp, c) for a, exp, c in self._points if exp == 0 or exp > now]
        return visible

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        side = min(self.width() - 24, self.height() - 64)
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

        # 方向点：0° 正上方，向左为正（逆时针）；颜色由来源模式决定
        for azimuth, color in self._visible_points():
            rad = math.radians(azimuth)
            pos = QPointF(
                center.x() - radius * 0.82 * math.sin(rad),
                center.y() - radius * 0.82 * math.cos(rad),
            )
            painter.setPen(QPen(QColor(color), 2))
            painter.setBrush(QColor(color))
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
            "橙色模拟 · 蓝色回放 · 绿色实时",
        )
        painter.setPen(QColor(COLORS["amber"]))
        painter.drawText(
            QRectF(rect.left(), rect.top() - 24, side, 20),
            Qt.AlignmentFlag.AlignHCenter,
            "声源方向雷达",
        )
        painter.end()


class HudWindow(QWidget):
    def __init__(self, context: AppContext) -> None:
        super().__init__()
        self._context = context
        self._video_source = None
        self.setWindowTitle("声遇 EchoMeet 眼镜模拟器（P5 实景 + 雷达）")
        self.setMinimumSize(1080, 620)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        self._banner = QLabel("")
        self._banner.setObjectName("banner")
        layout.addWidget(self._banner)
        self._refresh_banner()

        body = QHBoxLayout()
        body.setSpacing(14)

        # 左眼：实景背景 + 雷达叠加
        left = QVBoxLayout()
        self._background = LiveBackground()
        self._background.on_frame.connect(self._publish_camera_frame)
        self._camera_sequence=0
        left.addWidget(self._background, stretch=1)
        self._radar = SimulatedRadar()
        left.addWidget(self._radar, stretch=1)
        body.addLayout(left, stretch=3)

        subtitle = QFrame()
        subtitle.setObjectName("placeholder")
        sub_layout = QVBoxLayout(subtitle)
        sub_title = QLabel("字幕区")
        sub_title.setObjectName("sectionTitle")
        self._caption_source = QLabel("字幕：未启动")
        self._caption_source.setObjectName("muted")
        self._caption_status = QLabel()
        self._caption_status.setObjectName("muted")
        self._caption_status.setTextFormat(Qt.TextFormat.PlainText)
        self._caption_status.setWordWrap(True)
        self._caption = QLabel("")
        self._caption.setTextFormat(Qt.TextFormat.PlainText)
        self._caption.setObjectName("sectionTitle")
        self._caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._caption.setWordWrap(True)
        sub_layout.addWidget(sub_title)
        sub_layout.addWidget(self._caption_source)
        sub_layout.addWidget(self._caption, stretch=1)
        sub_layout.addWidget(self._caption_status)

        # 方向/来源/置信状态（P5 任务 2 要求）
        self._direction_label = QLabel("方向：未知（未收到方向估计）")
        self._direction_label.setObjectName("muted")
        self._direction_label.setWordWrap(True)
        sub_layout.addWidget(self._direction_label)

        self._confidence_label = QLabel("置信：— · 来源：— · 坐标系：—")
        self._confidence_label.setObjectName("muted")
        self._confidence_label.setWordWrap(True)
        sub_layout.addWidget(self._confidence_label)

        body.addWidget(subtitle, stretch=2)

        layout.addLayout(body, stretch=1)

        # 视频源控制行
        control_row = QHBoxLayout()
        self._camera_btn = QPushButton("启动实景摄像头")
        self._camera_btn.clicked.connect(self._toggle_camera)
        self._file_btn = QPushButton("载入预录视频…")
        self._file_btn.clicked.connect(self._choose_file)
        self._video_stop_btn = QPushButton("停止实景")
        self._video_stop_btn.setEnabled(False)
        self._video_stop_btn.clicked.connect(self._stop_video)
        control_row.addWidget(self._camera_btn)
        control_row.addWidget(self._file_btn)
        control_row.addWidget(self._video_stop_btn)
        control_row.addStretch(1)
        self._video_label = QLabel("视频源：未启动（背景为空状态）")
        self._video_label.setObjectName("muted")
        control_row.addWidget(self._video_label)
        layout.addLayout(control_row)

        self._status = QLabel(
            f"会话：未开始 · 数据源：{context.source_mode.value} · "
            f"软件 v{context.software_version} / 协议 {context.event_schema_version}"
        )
        self._status.setObjectName("muted")
        layout.addWidget(self._status)

        # 与科研控制台订阅同一个 EventBus
        self._event_bridge = QtEventBridge(context.bus)
        self._event_bridge.event_received.connect(self._on_current_event)
        self._refresh_timer=QTimer(self)
        self._refresh_timer.timeout.connect(self._radar.update)
        self.set_refresh_rate(context.settings.ui.hud_refresh_hz)
        self._refresh_timer.start()

    def set_refresh_rate(self, fps: int) -> None:
        self._refresh_timer.setInterval(max(1,round(1000/max(1,min(120,fps)))))

    def set_caption(self, text: str, source: str | None = None) -> None:
        self._caption.setText(text)
        if source is not None:
            self._caption_source.setText(f"字幕：{source}")

    def append_caption(self, text: str) -> None:
        recent = [*self._caption.text().splitlines(), text.replace("\n", " ")]
        self._caption.setText("\n".join(recent[-3:])[-160:])

    def set_caption_status(self, text: str) -> None:
        self._caption_status.setText(text)

    # ---- 实景背景 ----

    def _refresh_banner(self) -> None:
        camera_report = next(
            (r for r in self._context.device_reports if r.kind == "camera"), None
        )
        camera_status = camera_report.display_status if camera_report else "NOT_VERIFIED"
        self._banner.setText(
            f"数据源：{self._context.source_mode.value} · 摄像头 {camera_status} · "
            "背景不可用时保持空状态（不使用伪装实景）"
        )

    def _toggle_camera(self) -> None:
        if self._video_source is not None:
            self._stop_video()
            return
        source = CameraVideoSource(index=self._context.settings.camera.index, target_fps=15.0)
        try:
            self._background.attach_source(source)
        except Exception as exc:  # noqa: BLE001
            self._video_label.setText(f"视频源：摄像头启动失败 —— {exc}")
            self._background.detach_source()
            self._video_source = None
            return
        self._video_source = source
        self._camera_btn.setEnabled(False)
        self._video_stop_btn.setEnabled(True)
        self._video_label.setText("视频源：真实摄像头（实时）")
        if self._context.sessions.active is None:
            self._context.start_session(SourceMode.LIVE,note="相机采集")

    def _publish_camera_frame(self, frame, mono_ns) -> None:
        session=self._context.sessions.active
        if session is None or session.mode is not SourceMode.LIVE or self._video_source is None or self._video_source.kind is not VideoSourceKind.CAMERA:
            return
        seq=self._camera_sequence;self._camera_sequence+=1
        try:
            self._context.bus.publish(EventEnvelope(event_id=f'{session.session_id}:camera:{seq}',
                session_id=session.session_id,sequence=seq,event_type=EventType.CAMERA_FRAME_REF,
                source_mode=SourceMode.LIVE,source_id='live:camera',monotonic_ns=int(mono_ns),utc=now_utc(),
                coordinate_frame=CoordinateFrame.CAMERA,payload=CameraPayload(
                    self._context.buffers.put(frame.copy()),seq,frame.shape[1],frame.shape[0])))
        except Exception as exc:self._context.logger.warning('相机帧发布失败：%s',exc)

    def _choose_file(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择预录实景视频",
            "",
            "视频文件 (*.mp4 *.avi *.mkv *.mov);;所有文件 (*)",
        )
        if not path:
            return
        self._stop_video()
        source = FileVideoSource(path, target_fps=15.0, loop=True)
        try:
            self._background.attach_source(source)
        except Exception as exc:  # noqa: BLE001
            self._video_label.setText(f"视频源：无法打开预录视频 —— {exc}")
            self._background.detach_source()
            self._video_source = None
            return
        self._video_source = source
        self._camera_btn.setEnabled(False)
        self._video_stop_btn.setEnabled(True)
        self._video_label.setText(f"视频源：预录素材（非实时）{path}")

    def _stop_video(self) -> None:
        self._background.detach_source()
        self._video_source = None
        self._camera_btn.setEnabled(True)
        self._video_stop_btn.setEnabled(False)
        self._video_label.setText("视频源：未启动（背景为空状态）")

    # ---- 事件 ----

    def _on_current_event(self,envelope):
        active=self._context.sessions.active
        if active is not None and envelope.session_id==active.session_id:
            self._on_event(envelope)

    def _on_event(self, envelope: EventEnvelope) -> None:
        self._refresh_banner()
        session = self._context.sessions.active
        if session is not None:
            self._status.setText(
                f"会话：{session.session_id[:8]}… · 数据源：{envelope.source_mode.value} · "
                f"软件 v{self._context.software_version} / "
                f"协议 {self._context.event_schema_version}"
            )
        if envelope.event_type is EventType.DOA_ESTIMATE:
            payload = envelope.payload
            frame = getattr(envelope.coordinate_frame, "value", envelope.coordinate_frame)
            mode = getattr(envelope.source_mode, "value", envelope.source_mode)
            if payload.valid:
                color = _MODE_COLORS.get(envelope.source_mode)
                array_angle = payload.azimuth_array_deg if payload.azimuth_array_deg is not None else payload.azimuth_deg
                mirror = payload.mirror_azimuth_array_deg
                if mirror is not None:
                    self._radar.clear_points()
                self._radar.add_point(array_angle, envelope.expires_monotonic_ns, color)
                side = "偏左" if payload.azimuth_deg > 10 else "偏右" if payload.azimuth_deg < -10 else "靠近中线"
                sector = f" · {side}" if payload.algorithm == "esp32-gcc-phat" else ""
                if mirror is not None and circular_distance(array_angle, mirror) > 0:
                    self._radar.add_point(mirror, envelope.expires_monotonic_ns, color)
                    self._direction_label.setText(f"方向候选：{array_angle:+.1f}° / {mirror:+.1f}°{sector}（前后待定）")
                else:
                    self._direction_label.setText(f"方向：{payload.azimuth_deg:+.1f}°{sector}（{_frame_label(frame)}）")
                reliability = payload.reliability
                confidence_text = (
                    f"置信：{reliability:.2f}"
                    if reliability is not None
                    else "置信：—"
                )
                self._confidence_label.setText(
                    f"{confidence_text}"
                    f" · 来源：{_MODE_LABELS.get(envelope.source_mode, mode)}"
                    f" · 坐标系：{frame}"
                )
            else:
                # 未知时绝不显示角度，避免误导
                self._radar.clear_points()
                self._direction_label.setText(
                    "方向：未知（静音或信号质量不足，不输出猜测值）"
                )
                reliability = payload.reliability
                self._confidence_label.setText(
                    "置信：—"
                    f" · 来源：{_MODE_LABELS.get(envelope.source_mode, mode)}"
                    " · 坐标系：—"
                )
        elif envelope.event_type is EventType.DEVICE_STATUS:
            payload = envelope.payload
            if getattr(payload, "kind", "") in ("camera", "audio", "imu"):
                kind_label = {
                    "camera": "摄像头",
                    "audio": "麦克风",
                    "imu": "IMU",
                }.get(payload.kind, payload.kind)
                state = getattr(payload, "state", "")
                self._status.setText(
                    f"设备 {kind_label}：{getattr(state, 'value', state)} · "
                    f"软件 v{self._context.software_version} / "
                    f"协议 {self._context.event_schema_version}"
                )
        if envelope.event_type is EventType.CAMERA_FRAME_REF:
            # 摄像头引用事件只更新视频源说明，不渲染像素（像素不经总线）
            if envelope.source_mode is SourceMode.REPLAY:
                try:
                    frame=self._context.buffers.get(envelope.payload.buffer_id)
                    self._background._render_frame(frame,envelope.monotonic_ns)
                    self._background._source_kind=VideoSourceKind.FILE
                    self._video_label.setText("视频源：实验相机帧回放（非实时）")
                except KeyError:
                    self._background.detach_source()
                    self._video_label.setText("实验未保存相机帧：背景为空状态")

    def clear_transient_state(self) -> None:
        """清空瞬态可视化状态（雷达方向点）。

        **回放跳转必须调用**：跳到新时刻后，旧时刻残留的方向点会让观看者
        误以为那是当前方位。字幕区与实景背景不属于瞬态状态，保留。
        """
        self._radar.clear_points()
        if self._context.source_mode is SourceMode.REPLAY:
            self._background.detach_source()

    def showEvent(self, event) -> None:
        self._event_bridge.start()
        if not self._refresh_timer.isActive():
            self._refresh_timer.start()
        super().showEvent(event)

    def closeEvent(self, event) -> None:
        self._refresh_timer.stop()
        self._event_bridge.close()
        self._radar.clear_points()
        self._stop_video()
        super().closeEvent(event)
