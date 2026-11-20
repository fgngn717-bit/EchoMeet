"""科研控制台主窗口（P1）。

显示：版本/协议版本、模拟模式横幅、设备真实探测状态、会话/事件流面板、运行日志。
事件流面板展示 EventBus 分发的统一事件（P1 仅模拟来源），明确标注 simulated。
不显示任何伪造的真实采集数据或"已连接"状态。
"""

from __future__ import annotations

from PySide6.QtCore import QObject, Qt, Signal, QTimer
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from echomeet.app.bootstrap import AppContext
from echomeet.core.events import EventType
from echomeet.core.logging_setup import CallbackHandler
from echomeet.core.status import DeviceState, SourceMode
from echomeet.sources.scenarios import demo_stream
from echomeet.sources.simulated import SimulatedSource
from echomeet.ui.event_bridge import QtEventBridge
from echomeet.ui.theme import COLORS

_KIND_LABELS = {"audio": "麦克风阵列 (XVF3800)", "imu": "IMU (WT901C-TTL)", "camera": "摄像头"}


class _LogBridge(QObject):
    """把日志回调安全转发到 Qt 主线程。"""

    message = Signal(str)


class ConsoleWindow(QMainWindow):
    def __init__(self, context: AppContext) -> None:
        super().__init__()
        self._context = context
        self._hud = None
        self._sim: SimulatedSource | None = None
        self._timer: QTimer | None = None
        self._event_counts: dict[str, int] = {t.value: 0 for t in EventType}
        self._last_doa_azimuth: float | None = None
        self.setWindowTitle(
            f"声遇 EchoMeet 科研控制台 v{context.software_version}（P1 事件框架）"
        )
        self.resize(980, 640)

        central = QWidget(self)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        self._banner = QLabel(
            f"模拟模式 SIMULATED · 事件协议 {context.event_schema_version} · "
            "本阶段未接入真实采集，硬件验收均为 PENDING_HARDWARE"
        )
        self._banner.setObjectName("banner")
        layout.addWidget(self._banner)

        self._session_label = QLabel("会话：未开始（点击「开始模拟事件流」以建立会话）")
        self._session_label.setObjectName("muted")
        layout.addWidget(self._session_label)

        # ---- 事件流面板（P1 新增，数据必标 simulated）----
        event_title = QLabel("事件流（统一 EventEnvelope，当前仅模拟来源）")
        event_title.setObjectName("sectionTitle")
        layout.addWidget(event_title)

        event_row = QHBoxLayout()
        self._start_btn = QPushButton("开始模拟事件流")
        self._start_btn.clicked.connect(self._start_simulated_stream)
        self._stop_btn = QPushButton("结束会话")
        self._stop_btn.setEnabled(False)
        self._stop_btn.clicked.connect(self._stop_stream)
        event_row.addWidget(self._start_btn)
        event_row.addWidget(self._stop_btn)
        event_row.addStretch(1)
        self._stats_label = QLabel("累计：音频帧 0 · 姿态 0 · 方向估计 0 · 相机帧 0 · 设备状态 0")
        self._stats_label.setObjectName("muted")
        event_row.addWidget(self._stats_label)
        layout.addLayout(event_row)

        self._doa_label = QLabel("最近方向估计：无（等待事件）")
        self._doa_label.setObjectName("muted")
        layout.addWidget(self._doa_label)

        title = QLabel("设备状态（只读探测，未验证能力不显示为通过）")
        title.setObjectName("sectionTitle")
        layout.addWidget(title)

        self._table = QTableWidget(0, 3)
        self._table.setHorizontalHeaderLabels(["设备", "状态", "说明"])
        self._table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self._table.verticalHeader().setVisible(False)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        layout.addWidget(self._table)

        buttons = QHBoxLayout()
        self._refresh_btn = QPushButton("刷新设备状态")
        self._refresh_btn.clicked.connect(self._refresh_devices)
        self._hud_btn = QPushButton("打开眼镜模拟器")
        self._hud_btn.clicked.connect(self._toggle_hud)
        self._doctor_btn = QPushButton("环境诊断")
        self._doctor_btn.clicked.connect(self._run_doctor)
        for btn in (self._refresh_btn, self._hud_btn, self._doctor_btn):
            buttons.addWidget(btn)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        log_title = QLabel("运行日志")
        log_title.setObjectName("sectionTitle")
        layout.addWidget(log_title)
        self._log_view = QPlainTextEdit()
        self._log_view.setReadOnly(True)
        self._log_view.setMaximumBlockCount(2000)
        layout.addWidget(self._log_view, stretch=1)

        self.setCentralWidget(central)

        self._log_bridge = _LogBridge()
        self._log_bridge.message.connect(self._append_log)
        self._log_handler = CallbackHandler(self._log_bridge.message.emit)
        import logging

        self._log_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s: %(message)s"))
        context.logger.addHandler(self._log_handler)

        # 订阅事件总线：与其他窗口共享同一事件流
        self._event_bridge = QtEventBridge(context.bus)
        self._event_bridge.event_received.connect(self._on_event)

        self._populate_devices()

    # ---- 事件流 ----
    def _start_simulated_stream(self) -> None:
        if self._sim is not None:
            return
        assert self._context.bus is not None
        session = self._context.start_session(
            SourceMode.SIMULATED, note="控制台手动启动的模拟事件流"
        )
        self._event_counts = {t.value: 0 for t in EventType}
        self._last_doa_azimuth = None
        self._sim = SimulatedSource(demo_stream(), source_id="sim:console-demo")
        self._sim.bind(session)
        self._sim.start(self._context.bus)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._on_timer)
        self._timer.start(50)
        self._start_btn.setEnabled(False)
        self._stop_btn.setEnabled(True)
        self._session_label.setText(
            f"会话：{session.session_id[:8]}…（模式 simulated · 事件流进行中）"
        )
        self._context.logger.info("模拟事件流开始（来源 %s）", self._sim.source_id)

    def _on_timer(self) -> None:
        if self._sim is None or self._context.bus is None:
            return
        published = self._sim.tick(self._context.bus)
        if published == 0 and not self._sim.has_pending:
            self._context.logger.info("模拟事件流播放完毕，自动结束会话")
            self._stop_stream()

    def _stop_stream(self) -> None:
        if self._timer is not None:
            self._timer.stop()
            self._timer = None
        if self._sim is not None:
            self._sim.stop()
            self._sim = None
        if self._context.sessions.active is not None:
            self._context.end_session()
        self._start_btn.setEnabled(True)
        self._stop_btn.setEnabled(False)
        total = sum(self._event_counts.values())
        self._session_label.setText(f"会话：已结束（本会话共分发 {total} 个事件）")

    def _on_event(self, envelope) -> None:
        self._event_counts[envelope.event_type.value] += 1
        if envelope.event_type is EventType.DOA_ESTIMATE and envelope.payload.valid:
            self._last_doa_azimuth = envelope.payload.azimuth_deg
        self._stats_label.setText(
            "累计：音频帧 {} · 姿态 {} · 方向估计 {} · 相机帧 {} · 设备状态 {}".format(
                self._event_counts[EventType.AUDIO_FRAME.value],
                self._event_counts[EventType.IMU_POSE.value],
                self._event_counts[EventType.DOA_ESTIMATE.value],
                self._event_counts[EventType.CAMERA_FRAME_REF.value],
                self._event_counts[EventType.DEVICE_STATUS.value],
            )
        )
        if self._last_doa_azimuth is not None:
            self._doa_label.setText(
                f"最近方向估计：{self._last_doa_azimuth:+.1f}°（simulated，非实测）"
            )

    # ---- 设备面板 ----
    def _populate_devices(self) -> None:
        reports = self._context.device_reports
        self._table.setRowCount(len(reports))
        for row, report in enumerate(reports):
            kind_item = QTableWidgetItem(_KIND_LABELS.get(report.kind, report.kind))
            status_item = QTableWidgetItem(report.display_status)
            color = {
                DeviceState.ERROR: COLORS["red"],
                DeviceState.DETECTED: COLORS["amber"],
                DeviceState.NOT_VERIFIED: COLORS["amber"],
            }.get(report.state, COLORS["muted"])
            status_item.setForeground(_qcolor(color))
            detail_item = QTableWidgetItem(report.detail)
            self._table.setItem(row, 0, kind_item)
            self._table.setItem(row, 1, status_item)
            self._table.setItem(row, 2, detail_item)
        self._table.resizeRowsToContents()

    def _refresh_devices(self) -> None:
        self._context.refresh_devices()
        self._populate_devices()

    # ---- HUD ----
    def attach_hud(self, hud) -> None:
        self._hud = hud

    def _toggle_hud(self) -> None:
        if self._hud is None:
            return
        if self._hud.isVisible():
            self._hud.hide()
            self._hud_btn.setText("打开眼镜模拟器")
        else:
            self._hud.show()
            self._hud.raise_()
            self._hud_btn.setText("隐藏眼镜模拟器")

    # ---- 诊断 ----
    def _run_doctor(self) -> None:
        from echomeet.tools.doctor import collect_report

        report = collect_report(self._context.settings)
        self._context.logger.info("环境诊断：\n%s", report)

    # ---- 日志 ----
    def _append_log(self, line: str) -> None:
        self._log_view.appendPlainText(line)

    def closeEvent(self, event) -> None:
        if self._timer is not None:
            self._timer.stop()
        self._event_bridge.close()
        self._context.logger.removeHandler(self._log_handler)
        super().closeEvent(event)


def _qcolor(hex_color: str):
    from PySide6.QtGui import QColor

    return QColor(hex_color)