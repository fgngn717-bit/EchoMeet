"""实验面板（P6/G5 页面）：录制控制、实验列表、回放控件、评测查看。

诚实性要点：
- **录制授权状态必须可见**：未授权时面板显著标注"不持久化音视频"；
- **未标注真值的实验在列表中明确标"无真值"**，报告查看区只显示
  "未验证"说明，不显示任何误差数字；
- 回放控件驱动 :class:`~echomeet.sources.replay_scheduler.ReplayScheduler`，
  跳转时通过回调通知 HUD 清空过期状态。

接口预留（硬件后接）：
- ``start_experiment`` / ``stop_experiment`` 走
  :class:`~echomeet.experiments.service.ExperimentService`，
  硬件接入后无需改 UI —— 服务层已统一门控；
- 评测结果显示区直接渲染 Markdown 报告文本，未来可换成图表。
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QLineEdit,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSlider,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from echomeet.experiments.service import ExperimentService
from echomeet.sources.replay_scheduler import PlaybackState, ReplayScheduler
from echomeet.ui.theme import COLORS


class ExperimentPanel(QWidget):
    """实验记录与回放面板。

    信号：
        recording_started(str) —— 实验开始（experiment_id）
        recording_stopped(str) —— 实验结束（experiment_id）
        seek_requested(int) —— 回放跳转请求（纳秒位置），HUD 据此清空状态
        replay_state_changed(str) —— 回放状态变化（含暂停/恢复/结束）
    """

    recording_started = Signal(str)
    recording_stopped = Signal(str)
    seek_requested = Signal(int)
    replay_state_changed = Signal(str)

    def __init__(
        self,
        service: ExperimentService | None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = service  # 允许 None（无服务时面板只读 + 提示）
        self._scheduler: ReplayScheduler | None = None
        self._experiment_id = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        # ---- 录制控制区 ----
        record_group = QGroupBox("实验录制")
        form = QFormLayout(record_group)
        form.setSpacing(6)

        self._auth_research = QCheckBox("科研模式（允许记录原始数据）")
        self._auth_record = QCheckBox("录制授权（参与者知情同意）")
        self._auth_ground_truth = QCheckBox("本实验带人工标注真值")
        form.addRow(self._auth_research)
        form.addRow(self._auth_record)
        form.addRow(self._auth_ground_truth)

        self._persistence_note = QLabel("")
        self._persistence_note.setWordWrap(True)
        self._persistence_note.setStyleSheet(f"color: {COLORS['amber']};")
        form.addRow(self._persistence_note)

        button_row = QHBoxLayout()
        self._start_btn = QPushButton("开始实验")
        self._stop_btn = QPushButton("结束实验")
        self._stop_btn.setEnabled(False)
        self._start_btn.clicked.connect(self._on_start)
        self._stop_btn.clicked.connect(self._on_stop)
        button_row.addWidget(self._start_btn)
        button_row.addWidget(self._stop_btn)
        button_row.addStretch(1)
        form.addRow(button_row)

        self._record_status = QLabel("未录制")
        self._record_video=QCheckBox("另行授权保存相机帧（PNG 序列，占用较多空间；默认关闭）")
        form.addRow(self._record_video)
        self._record_status.setStyleSheet(f"color: {COLORS['muted']};")
        form.addRow(self._record_status)
        layout.addWidget(record_group)

        self._auth_research.toggled.connect(self._refresh_persistence_note)
        self._auth_record.toggled.connect(self._refresh_persistence_note)
        self._refresh_persistence_note()

        # ---- 实验列表区 ----
        list_group = QGroupBox("实验目录")
        list_layout = QVBoxLayout(list_group)
        self._table = QTableWidget(0, 6)
        self._table.setHorizontalHeaderLabels(
            ["实验 ID", "会话", "事件数", "真值", "音频", "完整性"]
        )
        self._table.horizontalHeader().setStretchLastSection(True)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setFixedHeight(160)
        # 斑马纹 + 去网格线：让 6 列信息表更好扫读
        self._table.setAlternatingRowColors(True)
        self._table.setShowGrid(False)
        self._table.verticalHeader().setVisible(False)
        self._table.verticalHeader().setDefaultSectionSize(28)
        list_layout.addWidget(self._table)
        refresh_row = QHBoxLayout()
        self._refresh_btn = QPushButton("刷新列表")
        self._refresh_btn.clicked.connect(self.refresh_experiments)
        verify_btn = QPushButton("复查选中实验完整性")
        verify_btn.clicked.connect(self._on_verify)
        refresh_row.addWidget(self._refresh_btn)
        refresh_row.addWidget(verify_btn)
        refresh_row.addStretch(1)
        list_layout.addLayout(refresh_row)
        share_row=QHBoxLayout()
        self._share_user=QLineEdit();self._share_user.setPlaceholderText("共享目标成员用户名（管理员）")
        self._share_raw=QCheckBox("同时授权原始数据回放与导出")
        share_button=QPushButton("共享选中实验")
        share_button.clicked.connect(self._on_share)
        revoke_button=QPushButton("撤回共享")
        revoke_button.clicked.connect(self._on_revoke)
        export_button=QPushButton("导出选中实验…")
        export_button.clicked.connect(self._on_export)
        for widget in (self._share_user,self._share_raw,share_button,revoke_button,export_button):share_row.addWidget(widget)
        list_layout.addLayout(share_row)
        layout.addWidget(list_group)

        # ---- 回放控制区 ----
        replay_group = QGroupBox("同步回放")
        replay_layout = QVBoxLayout(replay_group)
        open_row = QHBoxLayout()
        self._open_btn = QPushButton("载入选中实验…")
        self._open_btn.clicked.connect(self._on_open_replay)
        self._pause_btn = QPushButton("暂停")
        self._pause_btn.setEnabled(False)
        self._pause_btn.clicked.connect(self._on_toggle_pause)
        open_row.addWidget(self._open_btn)
        open_row.addWidget(self._pause_btn)
        open_row.addStretch(1)
        replay_layout.addLayout(open_row)

        slider_row = QHBoxLayout()
        self._slider = QSlider(Qt.Orientation.Horizontal)
        self._slider.setRange(0, 1000)
        self._slider.setEnabled(False)
        self._slider.sliderMoved.connect(self._on_slider_moved)
        self._slider.sliderPressed.connect(self._on_slider_pressed)
        self._position_label = QLabel("0 / 0 ms")
        slider_row.addWidget(self._slider, stretch=1)
        slider_row.addWidget(self._position_label)
        replay_layout.addLayout(slider_row)

        speed_row = QHBoxLayout()
        speed_label = QLabel("速度：")
        self._speed_label = QLabel("1.0×")
        for label_text, factor in (("0.5×", 0.5), ("1×", 1.0), ("2×", 2.0)):
            btn = QPushButton(label_text)
            btn.setFixedWidth(48)
            btn.clicked.connect(lambda _, f=factor: self._on_speed(f))
            speed_row.addWidget(btn)
        speed_row.addWidget(speed_label)
        speed_row.addWidget(self._speed_label)
        speed_row.addStretch(1)
        replay_layout.addLayout(speed_row)

        self._replay_status = QLabel("未载入回放")
        self._replay_status.setStyleSheet(f"color: {COLORS['muted']};")
        replay_layout.addWidget(self._replay_status)
        layout.addWidget(replay_group)

        # ---- 报告查看区 ----
        report_group = QGroupBox("评测报告（未标注真值时不显示误差数字）")
        report_layout = QVBoxLayout(report_group)
        self._report_view = QPlainTextEdit()
        self._report_view.setReadOnly(True)
        self._report_view.setPlaceholderText(
            "选中实验后点「查看报告」。\n"
            "无真值标注的实验会显示「未验证」说明，"
            "并且不显示任何平均误差等数字。"
        )
        self._report_view.setFixedHeight(150)
        report_layout.addWidget(self._report_view)
        report_row = QHBoxLayout()
        self._view_report_btn = QPushButton("查看选中实验报告")
        self._view_report_btn.clicked.connect(self._on_view_report)
        report_row.addWidget(self._view_report_btn)
        report_row.addStretch(1)
        report_layout.addLayout(report_row)
        layout.addWidget(report_group)

        if self._service is None:
            self._record_status.setText(
                "⚠ 实验服务未就绪（未提供 ExperimentService），"
                "面板处于只读模式。"
            )
            self._start_btn.setEnabled(False)
        self.refresh_experiments()

    # ---- 录制 ----

    def _refresh_persistence_note(self) -> None:
        research = self._auth_research.isChecked()
        authorized = self._auth_record.isChecked()
        if research and authorized:
            self._persistence_note.setText(
                "✅ 科研模式 + 已授权：本次实验**会**持久化原始音频/IMU 数据。"
            )
            self._persistence_note.setStyleSheet(f"color: {COLORS['green']};")
        else:
            missing = []
            if not research:
                missing.append("科研模式未开启")
            if not authorized:
                missing.append("未勾选录制授权")
            self._persistence_note.setText(
                f"⛔ {'；'.join(missing)}——本次实验**不会**持久化任何音视频数据，"
                "只记录事件元数据与算法日志。"
            )
            self._persistence_note.setStyleSheet(f"color: {COLORS['amber']};")

    def _on_start(self) -> None:
        if self._service is None:
            return
        try:
            recorder = self._service.start_experiment(
                research_mode=self._auth_research.isChecked(),
                recording_authorized=self._auth_record.isChecked(),
                ground_truth=None,
                record_video=self._record_video.isChecked(),
            )
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "无法开始实验", str(exc))
            return
        self._experiment_id = recorder.experiment_id
        self._start_btn.setEnabled(False)
        self._stop_btn.setEnabled(True)
        self._record_status.setText(
            f"录制中：{recorder.experiment_id}（{recorder.state.describe()}）"
        )
        self.recording_started.emit(self._experiment_id)

    def _on_stop(self) -> None:
        if self._service is None:
            return
        try:
            manifest = self._service.stop_experiment()
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "结束实验失败", str(exc))
            return
        self._start_btn.setEnabled(True)
        self._stop_btn.setEnabled(False)
        problems = manifest.verify_files(self._service.root / manifest.experiment_id)
        integrity = "✅ 完整" if not problems else f"⚠ {len(problems)} 项异常"
        self._record_status.setText(
            f"已完成：{manifest.experiment_id}（{manifest.event_count} 条事件，"
            f"{len(manifest.files)} 个文件，{integrity}）"
        )
        self.recording_stopped.emit(manifest.experiment_id)
        self.refresh_experiments()

    # ---- 列表 ----

    def refresh_experiments(self) -> None:
        self._table.setRowCount(0)
        if self._service is None:
            return
        entries = self._service.list_experiments()
        self._table.setRowCount(len(entries))
        for row, entry in enumerate(entries):
            self._table.setItem(row, 0, QTableWidgetItem(entry.experiment_id))
            self._table.setItem(row, 1, QTableWidgetItem(entry.session_id[:12]))
            self._table.setItem(row, 2, QTableWidgetItem(str(entry.event_count)))
            truth_item = QTableWidgetItem("有" if entry.ground_truth_labeled else "无")
            truth_item.setForeground(
                Qt.GlobalColor.green if entry.ground_truth_labeled else Qt.GlobalColor.darkYellow
            )
            self._table.setItem(row, 3, truth_item)
            audio_item = QTableWidgetItem("已存" if entry.audio_persisted else "未存")
            audio_item.setForeground(
                Qt.GlobalColor.green if entry.audio_persisted else Qt.GlobalColor.gray
            )
            self._table.setItem(row, 4, audio_item)
            self._table.setItem(row, 5, QTableWidgetItem("—"))

    def _selected_experiment_id(self) -> str | None:
        row = self._table.currentRow()
        if row < 0:
            return None
        item = self._table.item(row, 0)
        return item.text() if item else None

    def _on_verify(self) -> None:
        if self._service is None:
            return
        experiment_id = self._selected_experiment_id()
        if not experiment_id:
            QMessageBox.information(self, "提示", "请先在列表中选中一个实验。")
            return
        problems = self._service.verify(experiment_id)
        if problems:
            QMessageBox.warning(
                self, "完整性异常", "\n".join(problems)
            )
        else:
            QMessageBox.information(
                self, "完整性通过", f"{experiment_id}：全部文件 SHA-256 一致。"
            )

    # ---- 回放 ----

    def _on_open_replay(self) -> None:
        if self._service is None:
            return
        experiment_id = self._selected_experiment_id()
        if not experiment_id:
            QMessageBox.information(self, "提示", "请先在列表中选中一个实验。")
            return
        try:
            scheduler = self._service.open_replay(experiment_id)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "无法载入回放", str(exc))
            return
        self._scheduler = scheduler
        duration_ms = scheduler.status.duration_ms
        self._slider.setEnabled(True)
        self._pause_btn.setEnabled(True)
        self._pause_btn.setText("暂停")
        self._replay_status.setText(
            f"已载入 {experiment_id}（{scheduler.event_count} 条事件，"
            f"时长 {duration_ms} ms）——点「开始回放」需先在会话中绑定"
        )
        self.replay_state_changed.emit(f"loaded:{experiment_id}")

    def attach_session(self, session) -> None:
        """把调度器绑定到回放会话（由控制台统一管理会话）。"""
        if self._scheduler is None or session is None:
            return
        self._scheduler.bind(session)
        self._scheduler.start()
        self._replay_status.setText(f"{self._scheduler.status.describe()}")

    def tick_replay(self, bus, wall_ns: int | None = None) -> None:
        """由控制台的定时器驱动（UI 只发时间，算法在 worker）。"""
        if self._scheduler is None:
            return
        self._scheduler.tick(bus, wall_ns=wall_ns)
        status = self._scheduler.status
        self._position_label.setText(
            f"{status.position_ms} / {status.duration_ms} ms"
        )
        if not self._slider.isSliderDown():
            self._slider.setValue(int(status.progress_ratio * 1000))
        if status.state is PlaybackState.FINISHED:
            self._pause_btn.setText("回放结束")
            self._pause_btn.setEnabled(False)
            self.replay_state_changed.emit("finished")

    def _on_slider_pressed(self) -> None:
        if self._scheduler is not None:
            self._scheduler.pause()

    def _on_slider_moved(self, value: int) -> None:
        if self._scheduler is None:
            return
        result = self._scheduler.seek_ratio(value / 1000.0)
        self._pause_btn.setEnabled(True)
        self._pause_btn.setText("继续")
        self.seek_requested.emit(result.actual_ns)
        self._position_label.setText(
            f"{self._scheduler.status.position_ms} / "
            f"{self._scheduler.status.duration_ms} ms"
        )

    def _on_toggle_pause(self) -> None:
        if self._scheduler is None:
            return
        if self._scheduler.status.state is PlaybackState.PLAYING:
            self._scheduler.pause()
            self._pause_btn.setText("继续")
            self.replay_state_changed.emit("paused")
        else:
            self._scheduler.resume()
            self._pause_btn.setText("暂停")
            self.replay_state_changed.emit("playing")

    def _on_speed(self, factor: float) -> None:
        if self._scheduler is None:
            return
        actual = self._scheduler.set_speed(factor)
        self._speed_label.setText(f"{actual:g}×")

    # ---- 报告 ----

    def _on_view_report(self) -> None:
        if self._service is None:
            return
        experiment_id = self._selected_experiment_id()
        if not experiment_id:
            QMessageBox.information(self, "提示", "请先在列表中选中一个实验。")
            return
        try:self._report_view.setPlainText(self._service.read_report(experiment_id))
        except Exception as exc:self._report_view.setPlainText(str(exc))

    def _on_share(self):
        experiment_id=self._selected_experiment_id()
        if not experiment_id or self._service.accounts is None:return
        try:
            self._service.accounts.share_experiment(experiment_id,self._share_user.text().strip(),raw=self._share_raw.isChecked())
            self._record_status.setText("共享授权已保存")
        except Exception as exc:self._record_status.setText(str(exc))

    def _on_revoke(self):
        experiment_id=self._selected_experiment_id()
        if not experiment_id or self._service.accounts is None:return
        try:
            self._service.accounts.revoke_share(experiment_id,self._share_user.text().strip())
            self._record_status.setText("共享授权已撤回")
        except Exception as exc:self._record_status.setText(str(exc))

    def _on_export(self):
        experiment_id=self._selected_experiment_id()
        if not experiment_id:return
        path,_=QFileDialog.getSaveFileName(self,"导出已授权实验",f"{experiment_id}.zip","ZIP (*.zip)")
        if not path:return
        try:
            self._service.export_experiment(experiment_id,path)
            self._record_status.setText("实验已导出；原始目录保持原样")
        except Exception as exc:self._record_status.setText(str(exc))

    # ---- 测试辅助 ----

    @property
    def persistence_note_text(self) -> str:
        return self._persistence_note.text()

    @property
    def record_status_text(self) -> str:
        return self._record_status.text()

    @property
    def replay_status_text(self) -> str:
        return self._replay_status.text()
