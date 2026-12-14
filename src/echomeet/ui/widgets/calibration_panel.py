"""标定面板（G1/G2 接口预留）。

**当前状态**：硬件未接入，所有标定动作都返回"未连接，不能标定"，
**不产生任何伪造的标定结果**。

页面职责：
1. 展示当前使用的标定 ID（如 ``sim-calib-linear``），并明确标注
   ``verified=False``（合成几何）与 ``verified=True``（实测标定）的区别；
2. 展示通道映射与阵列几何（用于 G1 核对）；
3. 提供标定流程的入口按钮，硬件就绪后由 :class:`CalibrationService`
   真正执行。

接口预留（硬件接入后）：
- ``CalibrationService.start_channel_check()`` —— G1 四路通道顺序核对
- ``CalibrationService.start_imu_zero()`` —— G2 IMU 软件归零
- ``CalibrationService.start_array_geometry()`` —— 阵列几何测量
- 所有结果写入 ``configs/channel_map.json`` 与标定记录，并把
  ``verified`` 置为 True —— **这一步必须人工确认后才允许**。
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from echomeet.ui.theme import COLORS


class CalibrationPanel(QWidget):
    """标定与通道映射面板（硬件就绪前的接口预留）。"""

    calibration_requested = Signal(str)  # 动作名

    def __init__(
        self,
        geometry=None,
        device_reports=None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._geometry = geometry
        self._device_reports = list(device_reports or [])

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        # ---- 当前标定状态 ----
        status_group = QGroupBox("当前标定状态")
        status_form = QFormLayout(status_group)
        self._calib_id_label = QLabel("—")
        self._verified_label = QLabel("—")
        self._source_label = QLabel("—")
        status_form.addRow("标定 ID：", self._calib_id_label)
        status_form.addRow("是否实测验证：", self._verified_label)
        status_form.addRow("几何来源：", self._source_label)
        layout.addWidget(status_group)

        # ---- 阵列几何 ----
        geometry_group = QGroupBox("麦克风阵列几何（G1 核对用）")
        geometry_layout = QVBoxLayout(geometry_group)
        self._geometry_table = QTableWidget(0, 5)
        self._geometry_table.setHorizontalHeaderLabels(
            ["阵元", "通道号", "x (m)", "y (m)", "z (m)"]
        )
        self._geometry_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )
        self._geometry_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._geometry_table.setFixedHeight(120)
        geometry_layout.addWidget(self._geometry_table)
        self._geometry_note = QLabel("")
        self._geometry_note.setWordWrap(True)
        geometry_layout.addWidget(self._geometry_note)
        layout.addWidget(geometry_group)

        # ---- 通道映射 ----
        channel_group = QGroupBox("通道映射（G1 待实测确认）")
        channel_layout = QVBoxLayout(channel_group)
        self._channel_table = QTableWidget(0, 3)
        self._channel_table.setHorizontalHeaderLabels(["硬件通道", "逻辑角色", "状态"])
        self._channel_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )
        self._channel_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._channel_table.setFixedHeight(120)
        channel_layout.addWidget(self._channel_table)
        channel_note = QLabel(
            "通道角色目前是 Seeed 官方 FAQ 的**待验证假设**，"
            "真实路由必须用固定方位声源实测后才能固化。"
        )
        channel_note.setWordWrap(True)
        channel_note.setStyleSheet(f"color: {COLORS['amber']};")
        channel_layout.addWidget(channel_note)
        layout.addWidget(channel_group)

        # ---- 标定动作 ----
        action_group = QGroupBox("标定流程（需硬件接入）")
        action_layout = QVBoxLayout(action_group)
        button_row = QHBoxLayout()
        self._channel_btn = QPushButton("通道顺序核对（G1）")
        self._geometry_btn = QPushButton("阵列几何测量（G1）")
        self._imu_btn = QPushButton("IMU 软件归零（G2）")
        for button, action in (
            (self._channel_btn, "channel_check"),
            (self._geometry_btn, "array_geometry"),
            (self._imu_btn, "imu_zero"),
        ):
            button.setEnabled(False)
            button.setToolTip("硬件未接入，标定流程尚不可执行")
            button.clicked.connect(
                lambda _, a=action: self.calibration_requested.emit(a)
            )
            button_row.addWidget(button)
        button_row.addStretch(1)
        action_layout.addLayout(button_row)

        self._action_log = QPlainTextEdit()
        self._action_log.setReadOnly(True)
        self._action_log.setFixedHeight(110)
        action_layout.addWidget(self._action_log)
        layout.addWidget(action_group)

        self.refresh()

    # ---- 刷新 ----

    def set_context(self, geometry=None, device_reports=None) -> None:
        """更新几何与设备报告（启动时或刷新设备后调用）。"""
        if geometry is not None:
            self._geometry = geometry
        if device_reports is not None:
            self._device_reports = list(device_reports)
        self.refresh()

    def refresh(self) -> None:
        self._refresh_status()
        self._refresh_geometry()
        self._refresh_channels()
        self._refresh_actions()

    def _refresh_status(self) -> None:
        if self._geometry is None:
            self._calib_id_label.setText("未提供阵列几何")
            self._verified_label.setText("未知")
            self._source_label.setText("—")
            return
        calib_id = getattr(self._geometry, "calibration_id", "")
        verified = getattr(self._geometry, "verified", False)
        self._calib_id_label.setText(str(calib_id or "（空）"))
        if verified:
            self._verified_label.setText("✅ 已实测验证")
            self._verified_label.setStyleSheet(f"color: {COLORS['green']};")
            self._source_label.setText("实测标定")
        else:
            self._verified_label.setText("⚠ 未验证（合成几何假设）")
            self._verified_label.setStyleSheet(f"color: {COLORS['amber']};")
            self._source_label.setText(
                "合成假设" if str(calib_id).startswith("sim-") else "未验证来源"
            )

    def _refresh_geometry(self) -> None:
        self._geometry_table.setRowCount(0)
        microphones = list(getattr(self._geometry, "mics", []) or [])
        if not microphones:
            self._geometry_note.setText(
                "无几何数据。真实阵列几何需在 G1 阶段用卷尺测量后填入。"
            )
            return
        self._geometry_table.setRowCount(len(microphones))
        for row, mic in enumerate(microphones):
            self._geometry_table.setItem(row, 0, QTableWidgetItem(str(row)))
            self._geometry_table.setItem(
                row, 1, QTableWidgetItem(str(getattr(mic, "channel_index", row)))
            )
            self._geometry_table.setItem(
                row, 2, QTableWidgetItem(f"{float(mic.x):.4f}")
            )
            self._geometry_table.setItem(
                row, 3, QTableWidgetItem(f"{float(mic.y):.4f}")
            )
            self._geometry_table.setItem(
                row, 4, QTableWidgetItem(f"{float(mic.z):.4f}")
            )
        verified = getattr(self._geometry, "verified", False)
        self._geometry_note.setText(
            f"共 {len(microphones)} 个阵元；"
            + (
                "坐标系 x=上、y=左、z=前（声学约定）。"
                if verified
                else "这是**合成假设几何**，不是实测结果；"
                "G1 通过前不得据此宣称真实定位能力。"
            )
        )
        self._geometry_note.setStyleSheet(
            f"color: {COLORS['green'] if verified else COLORS['amber']};"
        )

    def _refresh_channels(self) -> None:
        """展示期望的通道角色（待验证假设必须显式标注）。"""
        try:
            from echomeet.devices.audio.probe import EXPECTED_CHANNEL_ROLES
        except Exception:  # noqa: BLE001
            EXPECTED_CHANNEL_ROLES = {}

        roles = dict(EXPECTED_CHANNEL_ROLES or {})
        self._channel_table.setRowCount(len(roles))
        for row, (hardware, role) in enumerate(sorted(roles.items())):
            self._channel_table.setItem(row, 0, QTableWidgetItem(str(hardware)))
            self._channel_table.setItem(row, 1, QTableWidgetItem(str(role)))
            status_item = QTableWidgetItem("待实测确认")
            status_item.setForeground(Qt.GlobalColor.darkYellow)
            self._channel_table.setItem(row, 2, status_item)
        if not roles:
            self._channel_table.setRowCount(0)

    def _refresh_actions(self) -> None:
        by_kind = {r.kind: r for r in self._device_reports}
        audio = by_kind.get("audio")
        imu = by_kind.get("imu")
        audio_ready = bool(audio and audio.is_usable)
        imu_ready = bool(imu and imu.is_usable)

        self._channel_btn.setEnabled(audio_ready)
        self._geometry_btn.setEnabled(audio_ready)
        self._imu_btn.setEnabled(imu_ready)
        for button, ready, kind, level in (
            (self._channel_btn, audio_ready, "麦克风阵列（G1）", "音频"),
            (self._geometry_btn, audio_ready, "麦克风阵列（G1）", "音频"),
            (self._imu_btn, imu_ready, "IMU（G2）", "IMU"),
        ):
            button.setToolTip(
                f"{kind} 已就绪，可执行标定"
                if ready
                else f"{level}设备未接入（PENDING_HARDWARE），标定流程不可执行"
            )

        lines = []
        lines.append(f"音频设备（G1）：{'✅ 可用' if audio_ready else '❌ 未接入'}")
        if audio is not None:
            lines.append(f"  {audio.display_status}：{audio.detail}")
        lines.append(f"IMU 设备（G2）：{'✅ 可用' if imu_ready else '❌ 未接入'}")
        if imu is not None:
            lines.append(f"  {imu.display_status}：{imu.detail}")
        lines.append("")
        lines.append(
            "以上状态为真实探测结果。硬件未接入时标定按钮保持禁用，"
            "**不会**生成占位标定数据。"
        )
        self._action_log.setPlainText("\n".join(lines))

    # ---- 测试辅助 ----

    @property
    def calib_id_text(self) -> str:
        return self._calib_id_label.text()

    @property
    def verified_text(self) -> str:
        return self._verified_label.text()

    @property
    def action_log_text(self) -> str:
        return self._action_log.toPlainText()

    def can_calibrate(self) -> dict[str, bool]:
        return {
            "channel_check": self._channel_btn.isEnabled(),
            "array_geometry": self._geometry_btn.isEnabled(),
            "imu_zero": self._imu_btn.isEnabled(),
        }
