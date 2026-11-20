"""科研控制台主窗口（P0 外壳）。

显示：版本/协议版本、模拟模式横幅、设备真实探测状态、运行日志。
不显示任何伪造的采集数据、方向估计或"已连接"状态。
P1 起接入 EventBus 后增加会话/波形/DOA 面板。
"""

from __future__ import annotations

from PySide6.QtCore import QObject, Qt, Signal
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
from echomeet.core.logging_setup import CallbackHandler
from echomeet.core.status import DeviceState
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
        self.setWindowTitle(
            f"声遇 EchoMeet 科研控制台 v{context.software_version}（P0 工程骨架）"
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

        self._session_label = QLabel("会话：未开始（事件总线与会话生命周期将在 P1 实现）")
        self._session_label.setObjectName("muted")
        layout.addWidget(self._session_label)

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

        self._populate_devices()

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
        self._context.logger.removeHandler(self._log_handler)
        super().closeEvent(event)


def _qcolor(hex_color: str):
    from PySide6.QtGui import QColor

    return QColor(hex_color)