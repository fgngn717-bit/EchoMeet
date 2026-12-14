"""科研控制台主窗口（P5 专业科研控制台）。

标签页布局：
- **实时监视**：波形 / 频谱 / DOA 极坐标 / IMU 姿态 + 状态灯
- **设备与探测**：设备状态表、探测与诊断按钮
- **算法参数**：可调参数（区分即时生效 / 必须重启）
- **实验与回放**：录制控制、实验列表、同步回放、评测报告
- **标定**：阵列几何与通道映射（G1/G2 接口预留）
- **隐私与账户**：隐私开关与权限判定（P7 接口预留）
- **日志**：运行日志

诚实性约束：所有面板在数据源未启动时显示空状态并写明原因，
不显示伪造波形/伪造连接/伪造标定。
"""

from __future__ import annotations

from dataclasses import replace
from queue import Empty
from uuid import uuid4

from PySide6.QtCore import QObject, QSettings, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from echomeet.app.bootstrap import AppContext
from echomeet.core.events import DoaPayload, EventEnvelope, EventType
from echomeet.core.logging_setup import CallbackHandler
from echomeet.core.status import DeviceState, SourceMode
from echomeet.core.timebase import now_monotonic_ns
from echomeet.sources.esp32_speech import SAMPLE_RATE, Esp32Speech, detect_esp32_port
from echomeet.sources.scenarios import demo_stream
from echomeet.sources.simulated import SimulatedSource
from echomeet.ui.event_bridge import QtEventBridge
from echomeet.ui.theme import COLORS
from echomeet.ui.console.audio_bridge import AudioVisualizer
from echomeet.ui.widgets.calibration_panel import CalibrationPanel
from echomeet.ui.widgets.experiment_panel import ExperimentPanel
from echomeet.ui.widgets.parameter_panel import ParameterPanel
from echomeet.ui.widgets.plots import (
    DoaPolarPlot,
    ImuPosePlot,
    SpectrumPlot,
    StatusLamp,
    WaveformPlot,
)
from echomeet.ui.widgets.privacy_panel import PrivacyPanel

_KIND_LABELS = {"audio": "麦克风阵列 (XVF3800)", "imu": "IMU (WT901C-TTL)", "camera": "摄像头"}


class _LogBridge(QObject):
    """把日志回调安全转发到 Qt 主线程。"""

    message = Signal(str)


class ConsoleWindow(QMainWindow):
    def __init__(self, context: AppContext) -> None:
        super().__init__()
        self._context = context
        from echomeet.accounts.local import AccountService, LocalAccountStore
        self._accounts = AccountService(LocalAccountStore(context.settings.project_root / "accounts" / "accounts.sqlite3"))
        self._hud = None
        self._speech: Esp32Speech | None = None
        self._speech_timer = QTimer(self, interval=60)
        self._speech_timer.timeout.connect(self._poll_speech)
        self._sim: SimulatedSource | None = None
        self._timer: QTimer | None = None
        self._imu_source = None
        self._imu_timer: QTimer | None = None
        self._audio_source = None
        self._audio_timer: QTimer | None = None
        self._doa_stats_timer: QTimer | None = None
        self._replay_timer: QTimer | None = None
        self._pcm_source = None
        self._pcm_timer = None
        self._event_counts: dict[str, int] = {t.value: 0 for t in EventType}
        self._last_doa_azimuth: float | None = None
        self.setWindowTitle(
            f"声遇 EchoMeet 科研控制台 v{context.software_version}（P5 专业控制台）"
        )
        self.resize(1240, 820)

        central = QWidget(self)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(14, 14, 14, 14)
        outer.setSpacing(10)

        self._banner = QLabel(
            f"默认模拟模式 SIMULATED · 事件协议 {context.event_schema_version} · "
            "实时采集须显式启动；方向估计使用合成几何（未实测标定），"
            "硬件关卡 G1/G2/G3 未实测通过前不显示为可用"
        )
        self._banner.setObjectName("banner")
        outer.addWidget(self._banner)

        self._session_label = QLabel("会话：未开始（点击「开始模拟事件流」以建立会话）")
        self._session_label.setObjectName("muted")
        outer.addWidget(self._session_label)

        # ---- 多标签页 ----
        self._tabs = QTabWidget()
        self._tabs.addTab(self._build_monitor_tab(), "实时监视")
        self._tabs.addTab(self._build_devices_tab(), "设备与探测")
        self._tabs.addTab(self._build_parameters_tab(), "算法参数")
        self._tabs.addTab(self._build_experiment_tab(), "实验与回放")
        self._tabs.addTab(self._build_calibration_tab(), "标定")
        self._tabs.addTab(self._build_privacy_tab(), "隐私与账户")
        self._tabs.addTab(self._build_log_tab(), "日志")
        outer.addWidget(self._tabs, stretch=1)

        self.setCentralWidget(central)

        self._log_bridge = _LogBridge()
        self._log_bridge.message.connect(self._append_log)
        self._log_handler = CallbackHandler(self._log_bridge.message.emit)
        import logging

        self._log_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s: %(message)s"))
        context.logger.addHandler(self._log_handler)

        # 订阅事件总线：与其他窗口共享同一事件流
        self._event_bridge = QtEventBridge(context.bus)
        self._event_bridge.event_received.connect(self._on_current_event)

        self._populate_devices()
        self._calibration_panel.set_context(
            geometry=context.doa_geometry, device_reports=context.device_reports
        )

    # ================= 页面构建 =================

    def _build_monitor_tab(self) -> QWidget:
        """实时监视页：四个绘图 + 状态灯 + 事件流控制。"""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 8, 4, 4)
        layout.setSpacing(8)

        # —— Hero 头部：项目名 + 阶段 + 徽章 ——
        hero = QFrame()
        hero.setObjectName("card")
        hero_layout = QHBoxLayout(hero)
        hero_layout.setContentsMargins(16, 12, 16, 12)
        hero_layout.setSpacing(14)

        title_box = QVBoxLayout()
        title_box.setSpacing(1)
        title_label = QLabel("声遇 EchoMeet · 声源定位与头动补偿")
        title_label.setObjectName("hero")
        title_box.addWidget(title_label)
        subtitle_label = QLabel(
            f"科研控制台 v{self._context.software_version} · "
            f"事件协议 {self._context.event_schema_version} · "
            "当前为模拟模式，硬件关卡 G1/G2/G3 未实测通过"
        )
        subtitle_label.setObjectName("heroSub")
        title_box.addWidget(subtitle_label)
        hero_layout.addLayout(title_box, stretch=1)

        badge = QLabel("P5 · 专业控制台")
        badge.setObjectName("pill")
        hero_layout.addWidget(badge, alignment=Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(hero)

        # 状态灯行
        lamps = QHBoxLayout()
        lamps.setSpacing(10)
        self._lamp_session = StatusLamp("会话")
        self._lamp_session.set_state("未开始", COLORS["muted"])
        self._lamp_doa = StatusLamp("方向估计")
        self._lamp_doa.set_state("未启动", COLORS["muted"])
        self._lamp_imu = StatusLamp("IMU")
        self._lamp_imu.set_state("未启动", COLORS["muted"])
        self._lamp_camera = StatusLamp("摄像头")
        camera_state = next(
            (r.display_status for r in self._context.device_reports if r.kind == "camera"),
            "未探测",
        )
        camera_color = COLORS["green"] if camera_state == "READY" else COLORS["amber"]
        self._lamp_camera.set_state(camera_state, camera_color)
        for lamp in (
            self._lamp_session,
            self._lamp_doa,
            self._lamp_imu,
            self._lamp_camera,
        ):
            lamps.addWidget(lamp)
        lamps.addStretch(1)
        layout.addLayout(lamps)

        # 绘图 2×2
        top_row = QHBoxLayout()
        self._waveform = WaveformPlot()
        self._board_waveform = WaveformPlot()
        self._board_waveform.configure(2, SAMPLE_RATE, comparison_labels=("M0 · 支架左", "M1 · 支架右"))
        self._waveform_stack = QStackedWidget()
        self._waveform_stack.addWidget(self._waveform)
        self._waveform_stack.addWidget(self._board_waveform)
        self._spectrum = SpectrumPlot()
        # 可视化桥：worker 采集线程 → Qt Signal → UI 线程渲染
        self._audio_visualizer = AudioVisualizer(
            self._waveform,
            self._spectrum,
            sample_rate_hz=int(self._context.settings.audio.sample_rate_hz),
        )
        top_row.addWidget(self._waveform_stack, stretch=1)
        top_row.addWidget(self._spectrum, stretch=1)
        layout.addLayout(top_row, stretch=1)

        bottom_row = QHBoxLayout()
        self._doa_plot = DoaPolarPlot()
        self._imu_plot = ImuPosePlot()
        bottom_row.addWidget(self._doa_plot, stretch=1)
        bottom_row.addWidget(self._imu_plot, stretch=1)
        layout.addLayout(bottom_row, stretch=1)

        # 事件流控制行（沿用 P1 逻辑）
        event_row = QHBoxLayout()
        self._start_btn = QPushButton("开始模拟事件流")
        self._start_btn.setObjectName("primary")
        self._start_btn.clicked.connect(self._start_simulated_stream)
        self._stop_btn = QPushButton("结束会话")
        self._stop_btn.setObjectName("danger")
        self._stop_btn.setEnabled(False)
        self._stop_btn.clicked.connect(self._stop_stream)
        event_row.addWidget(self._start_btn)
        self._pcm_btn = QPushButton("模拟四麦＋转头（算法验证）")
        self._pcm_btn.clicked.connect(self._start_pcm_simulation)
        event_row.addWidget(self._pcm_btn)
        event_row.addWidget(self._stop_btn)
        event_row.addStretch(1)
        self._stats_label = QLabel(
            "累计：音频帧 0 · 姿态 0 · 方向估计 0 · 相机帧 0 · 设备状态 0"
        )
        self._stats_label.setObjectName("muted")
        event_row.addWidget(self._stats_label)
        layout.addLayout(event_row)

        # 方向估计控制行（P4/G3，沿用原有逻辑）
        doa_row = QHBoxLayout()
        self._doa_start_btn = QPushButton("启动方向估计")
        self._doa_start_btn.clicked.connect(self._toggle_doa_source)
        self._doa_stop_btn = QPushButton("停止方向估计")
        self._doa_stop_btn.setEnabled(False)
        self._doa_stop_btn.clicked.connect(self._stop_doa_source)
        self._doa_comp_btn = QPushButton("头动补偿：开")
        self._doa_comp_btn.setCheckable(True)
        self._doa_comp_btn.setChecked(True)
        self._doa_comp_btn.toggled.connect(self._on_compensation_toggled)
        doa_row.addWidget(self._doa_start_btn)
        doa_row.addWidget(self._doa_stop_btn)
        doa_row.addWidget(self._doa_comp_btn)
        doa_row.addStretch(1)
        self._doa_stats_label = QLabel("估计状态：未启动")
        self._doa_stats_label.setObjectName("muted")
        doa_row.addWidget(self._doa_stats_label)
        layout.addLayout(doa_row)

        # 音频实时流控制行（硬件接入后的波形/频谱数据源）
        audio_row = QHBoxLayout()
        self._audio_start_btn = QPushButton("启动音频实时流")
        self._audio_start_btn.clicked.connect(self._toggle_audio_live)
        self._audio_stop_btn = QPushButton("停止音频实时流")
        self._audio_stop_btn.setEnabled(False)
        self._audio_stop_btn.clicked.connect(self._stop_audio_live)
        audio_row.addWidget(self._audio_start_btn)
        audio_row.addWidget(self._audio_stop_btn)
        audio_row.addStretch(1)
        self._audio_status_label = QLabel("音频：未启动")
        self._audio_status_label.setObjectName("muted")
        audio_row.addWidget(self._audio_status_label)
        layout.addLayout(audio_row)

        self._doa_label = QLabel("最近方向估计：无（等待事件）")
        self._doa_label.setObjectName("muted")
        layout.addWidget(self._doa_label)
        return page

    def _build_devices_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 8, 4, 4)

        title = QLabel("设备状态（只读探测，未验证能力不显示为通过）")
        title.setObjectName("sectionTitle")
        layout.addWidget(title)

        self._table = QTableWidget(0, 3)
        self._table.setHorizontalHeaderLabels(["设备", "状态", "说明"])
        self._table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.Stretch
        )
        self._table.verticalHeader().setVisible(False)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        # 斑马纹：长表格里交替行底色显著提升扫读效率
        self._table.setAlternatingRowColors(True)
        self._table.setShowGrid(False)
        self._table.verticalHeader().setDefaultSectionSize(30)
        layout.addWidget(self._table)

        buttons = QHBoxLayout()
        self._refresh_btn = QPushButton("刷新设备状态")
        self._refresh_btn.clicked.connect(self._refresh_devices)
        self._hud_btn = QPushButton("打开眼镜模拟器")
        self._hud_btn.clicked.connect(self._toggle_hud)
        self._doctor_btn = QPushButton("环境诊断")
        self._doctor_btn.clicked.connect(self._run_doctor)
        self._imu_btn = QPushButton("启动 IMU 实时流")
        self._imu_btn.clicked.connect(self._toggle_imu_live)
        self._probe_audio_btn = QPushButton("音频能力探测")
        self._probe_audio_btn.clicked.connect(self._run_probe_audio)
        self._probe_imu_btn = QPushButton("IMU 串口探测")
        self._probe_imu_btn.clicked.connect(self._run_probe_imu)
        for btn in (
            self._refresh_btn,
            self._hud_btn,
            self._doctor_btn,
            self._imu_btn,
            self._probe_audio_btn,
            self._probe_imu_btn,
        ):
            buttons.addWidget(btn)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        speech_controls = QHBoxLayout()
        self._speech_port = QLineEdit(detect_esp32_port())
        self._speech_port.setPlaceholderText("COM5")
        self._speech_port.setAccessibleName("ESP32 串口")
        self._speech_port.setMaximumWidth(110)
        self._speech_input = QComboBox()
        self._speech_input.addItem("ESP32 双麦字幕与方位", False)
        self._speech_input.addItem("电脑麦克风字幕 + ESP32 方位", True)
        self._esp32_settings = QSettings("EchoMeet", "EchoMeet")
        self._speech_reverse = QCheckBox("交换 ESP32 左右")
        self._speech_reverse.setToolTip("把声源放到支架正左侧。若显示偏右，勾选后再确认。")
        self._speech_reverse.setChecked(self._esp32_settings.value("esp32/reverse_left_right", False, type=bool))
        self._label_board_waveform(self._speech_reverse.isChecked())
        self._speech_reverse.toggled.connect(self._on_esp32_reverse_toggled)
        self._speech_btn = QPushButton("启动字幕与方位")
        self._speech_btn.clicked.connect(self._toggle_speech)
        self._speech_waveform_btn = QPushButton("查看双麦波形")
        self._speech_waveform_btn.clicked.connect(lambda: self._tabs.setCurrentIndex(0))
        self._speech_waveform_btn.setEnabled(False)
        speech_controls.addWidget(QLabel("ESP32 串口"))
        speech_controls.addWidget(self._speech_port)
        speech_controls.addWidget(self._speech_input)
        speech_controls.addWidget(self._speech_btn)
        speech_controls.addWidget(self._speech_waveform_btn)
        speech_controls.addWidget(self._speech_reverse)
        speech_controls.addStretch(1)
        layout.addLayout(speech_controls)
        self._speech_status = QLabel("ESP32 方位和中文识别等待启动")
        self._speech_status.setTextFormat(Qt.TextFormat.PlainText)
        self._speech_status.setWordWrap(True)
        layout.addWidget(self._speech_status)
        layout.addStretch(1)
        return page

    def _build_parameters_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 8, 4, 4)
        self._param_panel = ParameterPanel()
        self._param_panel.register_live_handler("display_gain", self._on_display_gain)
        self._param_panel.register_live_handler("hud_fps", self._on_hud_fps)
        for key,value in self._context.algorithm_parameters.items():
            self._param_panel.set_value(key,value)
        self._param_panel._pending.clear()
        self._param_panel._refresh_notice()
        self._param_panel.apply_requested.connect(self._on_restart_params_applied)
        layout.addWidget(self._param_panel, stretch=1)
        return page

    def _build_experiment_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 8, 4, 4)
        from echomeet.experiments.service import ExperimentService

        self._experiment_service = ExperimentService(
            self._context.settings.project_root / "experiments",
            self._context.sessions,
            self._context.bus,
            project_root=self._context.settings.project_root,
            buffers=self._context.buffers,
            accounts=self._accounts,
            metadata_provider=self._context.research_snapshot,
        )
        self._experiment_panel = ExperimentPanel(self._experiment_service)
        self._experiment_panel.recording_started.connect(self._on_recording_started)
        self._experiment_panel.recording_stopped.connect(self._on_recording_stopped)
        self._experiment_panel.seek_requested.connect(self._on_replay_seek)
        self._experiment_panel.replay_state_changed.connect(
            self._on_replay_state_changed
        )
        layout.addWidget(self._experiment_panel, stretch=1)
        return page

    def _build_calibration_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 8, 4, 4)
        self._calibration_panel = CalibrationPanel()
        self._calibration_panel.calibration_requested.connect(self._on_calibration_requested)
        layout.addWidget(self._calibration_panel, stretch=1)
        return page

    def _build_privacy_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 8, 4, 4)
        settings_path = self._context.settings.project_root / "configs" / "privacy.json"
        self._privacy_panel = PrivacyPanel(settings_path=settings_path, accounts=self._accounts)
        self._privacy_panel.settings_changed.connect(self._on_privacy_changed)
        self._privacy_panel.account_changed.connect(self._on_account_changed)
        layout.addWidget(self._privacy_panel, stretch=1)
        return page

    def _build_log_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 8, 4, 4)
        log_title = QLabel("运行日志")
        log_title.setObjectName("sectionTitle")
        layout.addWidget(log_title)
        self._log_view = QPlainTextEdit()
        self._log_view.setReadOnly(True)
        self._log_view.setMaximumBlockCount(2000)
        layout.addWidget(self._log_view, stretch=1)
        return page

    # ================= 页面回调 =================

    def _on_display_gain(self, value: object) -> None:
        """即时生效：波形显示增益。"""
        self._waveform.set_gain(float(value))
        self._board_waveform.set_gain(float(value))

    def _on_restart_params_applied(self, payload: dict) -> None:
        """用户确认应用需重启参数：写日志并提示重启方向估计。"""
        try:
            self._context.apply_algorithm_parameters(payload)
        except ValueError as exc:
            self._append_log(str(exc))
            return
        keys = "、".join(payload) if payload else "（无）"
        self._append_log(
            f"需重启参数已记录：{keys}。这些参数在下次启动方向估计时生效；"
            "当前会话行为不变。"
        )

    def _on_recording_started(self, experiment_id: str) -> None:
        self._append_log(f"实验 {experiment_id} 开始录制")
        self._lamp_session.set_state("录制中", COLORS["green"])

    def _on_recording_stopped(self, experiment_id: str) -> None:
        self._append_log(f"实验 {experiment_id} 录制完成，manifest 与哈希已写入")
        if self._context.sessions.active is None:
            self._lamp_session.set_state("未开始", COLORS["muted"])

    def _on_replay_seek(self, position_ns: int) -> None:
        """回放跳转 → 通知 HUD 清空过期状态。"""
        if self._doa_stats_timer is not None:
            self._stop_doa_source()
            self._toggle_doa_source()
        if self._hud is not None and hasattr(self._hud, "clear_transient_state"):
            self._hud.clear_transient_state()
        self._append_log(f"回放跳转至 {position_ns // 1_000_000} ms（HUD 状态已清空）")

    def _on_replay_state_changed(self, state: str) -> None:
        self._append_log(f"回放状态：{state}")
        if state.startswith("loaded:"):
            if self._context.sessions.active is not None:
                self._stop_stream()
            session = self._context.start_session(SourceMode.REPLAY, note="实验回放")
            self._experiment_panel.attach_session(session)
            self._stop_btn.setEnabled(True)
            self._start_btn.setEnabled(False)
            self._session_label.setText(f"会话：{session.session_id[:8]}（replay）")
        if self._replay_timer is None and (state == "playing" or state.startswith("loaded:")):
            self._replay_timer = QTimer(self)
            self._replay_timer.timeout.connect(self._on_replay_timer)
            self._replay_timer.start(100)

    def _on_replay_timer(self) -> None:
        if self._context.bus is None:
            return
        try:self._experiment_panel.tick_replay(self._context.bus)
        except Exception as exc:
            self._append_log(f"回放已停止：{exc}")
            self._stop_stream()
            return
        if self._experiment_panel._scheduler is not None and (
            self._experiment_panel._scheduler.status.state.value == "finished"
        ):
            self._replay_timer.stop()
            self._replay_timer = None

    def _on_hud_fps(self, value) -> None:
        if self._hud is not None:
            self._hud.set_refresh_rate(int(value))

    def _ensure_live_session(self):
        session = self._context.sessions.active
        if session is not None:
            if session.mode is not SourceMode.LIVE:
                raise ValueError("请先结束模拟或回放会话，再启动实时采集")
            return session
        session = self._context.start_session(SourceMode.LIVE, note="音频与 IMU 联合采集")
        self._start_btn.setEnabled(False)
        self._stop_btn.setEnabled(True)
        self._session_label.setText(f"会话：{session.session_id[:8]}（live）")
        return session

    def _finish_live_if_idle(self) -> None:
        if self._audio_source is not None or self._imu_source is not None or self._speech is not None:
            return
        if self._hud is not None and self._hud._video_source is not None:
            return
        session = self._context.sessions.active
        if session is not None and session.mode is SourceMode.LIVE:
            self._stop_doa_source()
            if self._experiment_service.is_recording:
                self._experiment_panel._on_stop()
            self._context.end_session()
            self._start_btn.setEnabled(True)
            self._stop_btn.setEnabled(False)

    def _start_pcm_simulation(self) -> None:
        if self._context.sessions.active is not None:
            self._append_log("请先结束当前会话，再开始 PCM 模拟")
            return
        from echomeet.sources.acoustic_simulation import AcousticSimulationSource
        ctx=self._context
        session=ctx.start_session(SourceMode.SIMULATED, note="合成 PCM 与头姿，非硬件实测")
        self._toggle_doa_source()
        self._pcm_source=AcousticSimulationSource(ctx.doa_geometry,ctx.buffers,
            ctx.settings.audio.sample_rate_hz,ctx.settings.audio.channels,ctx.settings.audio.raw_channels)
        self._pcm_source.bind(session); self._pcm_source.start(ctx.bus)
        self._audio_visualizer.attach(self._pcm_source)
        self._pcm_timer=QTimer(self);self._pcm_timer.timeout.connect(self._on_pcm_timer)
        self._pcm_timer.start(64)
        self._start_btn.setEnabled(False);self._stop_btn.setEnabled(True)
        self._session_label.setText(f"会话：{session.session_id[:8]}（simulated · 合成 PCM，非实测）")

    def _on_pcm_timer(self) -> None:
        if self._pcm_source is not None:
            self._pcm_source.tick(self._context.bus)

    def _on_calibration_requested(self, action: str) -> None:
        self._append_log(f"标定动作「{action}」被请求；硬件未接入，暂不执行")

    def _on_privacy_changed(self, settings) -> None:
        self._experiment_panel._auth_research.setChecked(settings.research_mode)
        self._experiment_panel._auth_record.setChecked(settings.recording_authorized and settings.allow_audio_persistence and settings.allow_imu_persistence)
        self._append_log(
            f"隐私设置已保存：科研模式={settings.research_mode}，"
            f"录制授权={settings.recording_authorized}"
        )

    def _on_account_changed(self, user) -> None:
        if user is None:
            self._stop_stream()
        self._experiment_panel.refresh_experiments()

    # ---- 事件流 ----
    def _start_simulated_stream(self) -> None:
        if self._sim is not None:
            return
        if self._context.sessions.active is not None:
            self._append_log("请先结束当前会话")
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
        self._lamp_session.set_state("模拟运行中", COLORS["amber"])
        self._context.logger.info("模拟事件流开始（来源 %s）", self._sim.source_id)

    def _on_timer(self) -> None:
        if self._sim is None or self._context.bus is None:
            return
        published = self._sim.tick(self._context.bus)
        if published == 0 and not self._sim.has_pending:
            self._context.logger.info("模拟事件流播放完毕，自动结束会话")
            self._stop_stream()

    def _stop_stream(self) -> None:
        self._stop_speech(finish_session=False)
        if self._hud is not None:
            self._hud._stop_video()
            self._hud.clear_transient_state()
        if self._pcm_timer is not None:
            self._pcm_timer.stop();self._pcm_timer=None
        if self._pcm_source is not None:
            self._pcm_source.stop();self._pcm_source=None
            self._audio_visualizer.detach()
        if self._audio_source is not None:
            self._stop_audio_live()
        if self._imu_source is not None:
            self._stop_imu_live()
        if self._experiment_service.is_recording:
            self._experiment_panel._on_stop()
        if self._replay_timer is not None:
            self._replay_timer.stop();self._replay_timer=None
        if self._experiment_panel._scheduler is not None:
            self._experiment_panel._scheduler.stop()
        if self._timer is not None:
            self._timer.stop()
            self._timer = None
        if self._sim is not None:
            self._sim.stop()
            self._sim = None
        # 会话结束必须先停 DOA 源：它持有会话绑定与总线订阅
        if self._context.doa_source is not None:
            self._stop_doa_source()
        if self._context.sessions.active is not None:
            self._context.end_session()
        self._start_btn.setEnabled(True)
        self._stop_btn.setEnabled(False)
        total = sum(self._event_counts.values())
        self._session_label.setText(f"会话：已结束（本会话共分发 {total} 个事件）")
        # 会话结束必须清空实时视图（否则残留上一个会话的数据）
        self._waveform.clear()
        self._spectrum.clear()
        self._doa_plot.clear()
        self._imu_plot.clear()
        self._lamp_session.set_state("已结束", COLORS["muted"])
        self._lamp_doa.set_state("未启动", COLORS["muted"])
        self._lamp_imu.set_state("未启动", COLORS["muted"])
    def _on_current_event(self, envelope) -> None:
        active=self._context.sessions.active
        if active is not None and envelope.session_id==active.session_id:
            self._on_event(envelope)

    def _on_event(self, envelope) -> None:
        self._event_counts[envelope.event_type.value] += 1
        if self._context.sessions.active is not None:
            self._stop_btn.setEnabled(True)
            self._start_btn.setEnabled(False)
        if envelope.event_type is EventType.AUDIO_FRAME and envelope.source_mode is SourceMode.REPLAY:
            try:self._audio_visualizer._on_samples(self._context.buffers.get(envelope.payload.buffer_id))
            except KeyError:pass

        # ---- 分发到实时绘图（UI 只渲染，不做算法）----
        if envelope.event_type is EventType.DOA_ESTIMATE:
            payload = envelope.payload
            if payload.valid:
                self._last_doa_azimuth = payload.azimuth_deg
            frame = getattr(
                envelope.coordinate_frame, "value", envelope.coordinate_frame
            )
            calib = envelope.calibration_id or "-"
            mode = getattr(envelope.source_mode, "value", envelope.source_mode)
            if payload.valid:
                angle_text = f"{payload.azimuth_deg:+.1f}°"
                mirror = payload.mirror_azimuth_array_deg
                if mirror is not None and mirror != payload.azimuth_deg:
                    angle_text += f" / {mirror:+.1f}°（前后候选）"
                self._doa_label.setText(
                    f"最近方向估计：{angle_text}（{mode}，{frame} 系，"
                    f"可靠性 {payload.reliability:.2f}，算法 {payload.algorithm}，"
                    f"标定 {calib}）"
                )
                is_head_frame = str(frame) in ("head","world_relative")
                self._doa_plot.push_estimate(
                    array_deg=payload.azimuth_array_deg if is_head_frame else payload.azimuth_deg,
                    mirror_array_deg=mirror,
                    head_deg=payload.azimuth_deg if is_head_frame else None,
                    confidence=payload.reliability,
                    valid=True,
                )
                self._lamp_doa.set_state(
                    f"{payload.azimuth_deg:+.1f}°", COLORS["green"]
                )
            else:
                self._doa_label.setText(
                    "最近方向估计：未知（静音或信号质量不足，不输出猜测值）"
                )
                self._doa_plot.push_estimate(
                    array_deg=None, confidence=payload.reliability, valid=False
                )
                self._lamp_doa.set_state("未知（不猜测）", COLORS["amber"])

        elif envelope.event_type is EventType.IMU_POSE:
            payload = envelope.payload
            self._imu_plot.push_pose(
                roll_deg=payload.roll_deg,
                pitch_deg=payload.pitch_deg,
                yaw_deg=payload.yaw_deg,
                age_ms=0,
            )
            yaw = payload.yaw_deg
            self._lamp_imu.set_state(
                f"yaw {yaw:+.0f}°" if yaw is not None else "姿态不完整",
                COLORS["green"] if yaw is not None else COLORS["amber"],
            )

        self._stats_label.setText(
            "累计：音频帧 {} · 姿态 {} · 方向估计 {} · 相机帧 {} · 设备状态 {}".format(
                self._event_counts[EventType.AUDIO_FRAME.value],
                self._event_counts[EventType.IMU_POSE.value],
                self._event_counts[EventType.DOA_ESTIMATE.value],
                self._event_counts[EventType.CAMERA_FRAME_REF.value],
                self._event_counts[EventType.DEVICE_STATUS.value],
            )
        )

    # ---- 音频实时流（波形/频谱数据源）----
    def _toggle_audio_live(self) -> None:
        """启动音频实时流：把设备样本接到波形与频谱图。

        诚实性：设备不可用时**不切换模式、不假装有波形**，
        只把真实失败原因写进状态标签与日志。
        """
        if self._audio_source is not None:
            self._stop_audio_live()
            return
        context = self._context
        if context.bus is None:
            return
        source = context.create_audio_source()
        try:
            session = self._ensure_live_session()
        except ValueError as exc:
            self._append_log(str(exc));return
        source.bind(session)
        try:
            source.start(context.bus)
        except Exception as exc:  # noqa: BLE001 - 设备问题必须如实报告
            source.stop()
            context.audio_source = None
            self._finish_live_if_idle()
            self._audio_status_label.setText(f"音频：启动失败 —— {exc}")
            self._append_log(f"音频实时流启动失败（未进入 live）：{exc}")
            return

        # 接上可视化桥：worker 采集线程 → Qt Signal → UI 渲染
        self._audio_visualizer.attach(source)
        self._audio_waveform_configure(source)
        self._audio_source = source
        self._audio_timer = QTimer(self)
        self._audio_timer.timeout.connect(self._on_audio_timer)
        self._audio_timer.start(50)
        self._audio_start_btn.setEnabled(False)
        self._audio_stop_btn.setEnabled(True)
        self._lamp_session.set_state("实时采集", COLORS["green"])
        self._audio_status_label.setText(
            f"音频：运行中（{source.device_name or '默认设备'}，"
            f"{source.channel_count} 通道）"
        )
        self._append_log(f"音频实时流开始（live，来源 {source.source_id}）")

    def _audio_waveform_configure(self, source) -> None:
        """按真实设备的通道数与采样率配置波形图。"""
        try:
            self._waveform.configure(
                channel_count=max(1, int(source.channel_count)),
                sample_rate=int(self._context.settings.audio.sample_rate_hz),
            )
        except Exception:  # noqa: BLE001 - 配置失败不应阻断采集
            pass

    def _on_audio_timer(self) -> None:
        if self._audio_source is None or self._context.bus is None:
            return
        published = self._audio_source.publish_pending(self._context.bus)
        bridge_stats = self._audio_visualizer.stats
        if self._audio_source.last_error:
            reason=self._audio_source.last_error
            self._stop_audio_live()
            self._audio_status_label.setText(
                f"音频：已断开 —— {reason}；可重新启动"
            )
            self._append_log(f"音频设备已断开：{reason}")
            return
        elif published or bridge_stats.blocks_received:
            self._audio_status_label.setText(
                f"音频：运行中 · {self._audio_source.stats.describe()} · "
                f"{bridge_stats.describe()}"
            )

    def _stop_audio_live(self) -> None:
        if self._audio_timer is not None:
            self._audio_timer.stop()
            self._audio_timer = None
        self._audio_visualizer.detach()
        if self._audio_source is not None:
            stats = self._audio_source.stats
            self._audio_source.stop()
            self._append_log(f"音频实时流停止：{stats.describe()}")
            self._audio_source = None
        self._context.audio_source = None
        self._finish_live_if_idle()
        self._audio_start_btn.setEnabled(True)
        self._audio_stop_btn.setEnabled(False)
        self._audio_status_label.setText("音频：已停止")
        self._waveform.clear()
        self._spectrum.clear()
        if self._context.sessions.active is not None:
            self._lamp_session.set_state("会话继续",COLORS["green"])
        else:
            self._lamp_session.set_state("已结束", COLORS["muted"])

    # ---- 方向估计（P4/G3）----
    def _toggle_doa_source(self) -> None:
        if self._speech is not None:
            self._append_log("ESP32 的方位已接入，请先停止字幕与方位再切换方向估计源。")
            return
        context = self._context
        if context.bus is None or context.sessions.active is None:
            self._append_log("先开始会话（点击「开始模拟事件流」），再启动方向估计。")
            return
        if self._doa_stats_timer is not None:
            return
        context.create_doa_source(with_compensation=getattr(self, "_comp_button_state", True))
        try:
            context.doa_source.attach_buffers(context.buffers)
            context.doa_source.bind(context.sessions.active)
            context.doa_source.start(context.bus)
        except Exception as exc:  # noqa: BLE001
            self._append_log(f"方向估计启动失败：{exc}")
            return
        self._doa_start_btn.setEnabled(False)
        self._doa_stop_btn.setEnabled(True)
        self._doa_stats_timer = QTimer(self)
        self._doa_stats_timer.timeout.connect(self._update_doa_stats)
        self._doa_stats_timer.start(500)
        self._append_log(
            f"方向估计已启动：几何 {context.doa_geometry.calibration_id}（合成几何，"
            "未实测标定；精度数字仅合成有效）"
        )

    def _stop_doa_source(self) -> None:
        source = self._context.doa_source
        if self._doa_stats_timer is not None:
            self._doa_stats_timer.stop()
            self._doa_stats_timer = None
        if source is None:
            return
        source.stop()
        self._doa_start_btn.setEnabled(True)
        self._doa_stop_btn.setEnabled(False)
        stats = source.stats
        self._doa_stats_label.setText(f"估计状态：已停止 · {stats.describe()}")
        self._append_log("方向估计已停止")

    def _on_compensation_toggled(self, checked: bool) -> None:
        """切换头动补偿开关。

        运行中不热切换（补偿器持有姿态状态，热换会丢姿态）；
        只在下次启动时生效 —— 通过 ``_pending_compensation`` 传递。
        """
        self._comp_button_state = checked
        self._doa_comp_btn.setText("头动补偿：开" if checked else "头动补偿：关")
        if self._context.doa_source is not None:
            self._append_log("补偿开关在下次启动方向估计时生效（运行中不热切换）。")

    def _update_doa_stats(self) -> None:
        source = self._context.doa_source
        if source is None:
            return
        stats = source.stats
        self._doa_stats_label.setText(f"估计状态：运行中 · {stats.describe()}")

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

    def _label_board_waveform(self, reversed_sides: bool) -> None:
        m0_side, m1_side = ("右", "左") if reversed_sides else ("左", "右")
        self._board_waveform.set_comparison_labels((f"M0 · 支架{m0_side}", f"M1 · 支架{m1_side}"))

    def _on_esp32_reverse_toggled(self, reversed_sides: bool) -> None:
        self._esp32_settings.setValue("esp32/reverse_left_right", reversed_sides)
        self._label_board_waveform(reversed_sides)

    def _toggle_speech(self) -> None:
        if self._speech is not None:
            self._stop_speech()
            return
        if self._doa_stats_timer is not None:
            self._speech_status.setText("请先在实时监视页停止当前方向估计")
            return
        port = self._speech_port.text().strip() or detect_esp32_port()
        if not port:
            self._speech_status.setText("请输入 ESP32 串口，例如 COM5")
            return
        try:
            session = self._ensure_live_session()
        except ValueError as exc:
            self._speech_status.setText(str(exc))
            return
        computer_mic = bool(self._speech_input.currentData())
        self._speech_port.setText(port)
        self._speech = Esp32Speech(port, computer_mic=computer_mic)
        self._speech_session_id = session.session_id
        self._speech_source_id = f"live:esp32:{uuid4().hex}"
        self._speech_sequence = 0
        self._speech_board_status = "正在打开串口"
        self._speech_audio_status = "等待音频"
        self._speech_waveform_status = "等待双麦波形"
        self._speech_model_status = "正在读取识别模型"
        self._speech_status.setText(f"正在连接 {port}")
        self._speech_btn.setText("停止字幕与方位")
        self._speech_port.setEnabled(False)
        self._speech_input.setEnabled(False)
        self._board_waveform.clear()
        self._waveform_stack.setCurrentWidget(self._board_waveform)
        self._speech_waveform_btn.setEnabled(True)
        if self._hud is not None:
            source = "电脑默认麦克风" if computer_mic else "ESP32 双麦"
            self._hud.show()
            self._hud.raise_()
            self._hud_btn.setText("隐藏眼镜模拟器")
            self._hud.set_caption("", source)
        self._speech.start()
        self._speech_timer.start()

    def _publish_board_direction(self, direction: DoaPayload) -> None:
        if direction.valid and self._speech_reverse.isChecked():
            array_angle = direction.azimuth_array_deg
            mirror = direction.mirror_azimuth_array_deg
            direction = replace(direction, azimuth_deg=-direction.azimuth_deg,
                                azimuth_array_deg=-array_angle if array_angle is not None else None,
                                mirror_azimuth_array_deg=-mirror if mirror is not None else None)
        now = now_monotonic_ns()
        self._speech_sequence += 1
        self._context.bus.publish(EventEnvelope(
            event_id=f"{self._speech_source_id}:{self._speech_sequence}",
            session_id=self._speech_session_id,
            sequence=self._speech_sequence,
            source_id=self._speech_source_id,
            event_type=EventType.DOA_ESTIMATE,
            source_mode=SourceMode.LIVE,
            monotonic_ns=now,
            expires_monotonic_ns=now + 350_000_000,
            payload=direction,
        ))

    def _poll_speech(self) -> None:
        active = self._context.sessions.active
        if active is None or active.session_id != self._speech_session_id:
            self._stop_speech(finish_session=False)
            return
        direction = None
        while True:
            try:
                kind, payload = self._speech.updates.get_nowait()
            except Empty:
                break
            if kind == "direction":
                direction = payload
            elif kind == "board":
                self._speech_board_status = payload
                if "断开" in payload:
                    direction = DoaPayload(0, False, "esp32-gcc-phat")
                    self._board_waveform.clear()
                    self._speech_waveform_status = "双麦波形已断开"
            elif kind == "caption" and self._hud is not None:
                self._hud.append_caption(payload)
            elif kind == "model":
                self._speech_model_status = payload
            elif kind == "status":
                self._speech_audio_status = payload
            elif kind == "waveform":
                self._speech_waveform_status, stereo = payload
                if not stereo:
                    self._board_waveform.clear()
        waveform = self._speech.take_waveform()
        if waveform is not None:
            self._board_waveform.push_samples(waveform)
        if direction is not None:
            self._publish_board_direction(direction)
        status = f"{self._speech_board_status} · {self._speech_waveform_status} · {self._speech_audio_status} · {self._speech_model_status}"
        self._speech_status.setText(status)
        if self._hud is not None:
            self._hud.set_caption_status(status)

    def _stop_speech(self, *, finish_session: bool = True) -> None:
        if self._speech is None:
            return
        self._speech_timer.stop()
        self._speech.stop()
        self._speech = None
        active = self._context.sessions.active
        if active is not None and active.session_id == self._speech_session_id:
            self._publish_board_direction(DoaPayload(0, False, "esp32-gcc-phat"))
        self._speech_btn.setText("启动字幕与方位")
        self._speech_port.setEnabled(True)
        self._speech_input.setEnabled(True)
        self._speech_waveform_btn.setEnabled(False)
        self._board_waveform.clear()
        self._waveform_stack.setCurrentWidget(self._waveform)
        self._speech_status.setText("ESP32 方位和中文识别已停止")
        if self._hud is not None:
            self._hud.set_caption("", "未启动")
            self._hud.set_caption_status("")
        if finish_session:
            self._finish_live_if_idle()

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

    # ---- P2 音频能力探测 ----
    def _run_probe_audio(self) -> None:
        """执行只读音频端点能力探测，结果写入 reports/ 并记录到日志。"""
        from echomeet.tools.probe_audio import build_report, format_markdown

        try:
            report = build_report(self._context.settings, test_open=False)
        except Exception as exc:  # noqa: BLE001 - 探测失败要显式告知，不静默
            self._context.logger.error("音频能力探测失败：%s", exc)
            return
        text = format_markdown(report)
        out = self._context.settings.project_root / "reports" / (
            f"audio_capability_{report['generated_utc']}.md"
        )
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(text + "\n", encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            self._context.logger.error("音频能力报告写入失败：%s", exc)
        self._context.logger.info(
            "音频能力探测完成：状态 %s；报告 %s",
            report["verification_status"],
            out,
        )
        # 同步刷新设备面板
        self._refresh_devices()

    # ---- P3 IMU 串口探测 ----
    def _run_probe_imu(self) -> None:
        """只读枚举串口；未接入时如实报告，不伪造连接。"""
        from echomeet.tools.probe_imu import format_markdown, probe_ports

        ports = probe_ports()
        text = format_markdown(None, ports)
        out = self._context.settings.project_root / "reports" / "imu_probe_latest.md"
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(text + "\n", encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            self._context.logger.error("IMU 探测报告写入失败：%s", exc)
        self._context.logger.info(
            "IMU 串口枚举：%d 个端口；报告 %s",
            len(ports),
            out,
        )

    # ---- P3 IMU 实时流 ----
    def _toggle_imu_live(self) -> None:
        """启动/停止 IMU 实时姿态流（live 模式）。

        无串口或打开失败时**不切换模式**、不伪造数据，只把错误写进日志。
        """
        if self._imu_timer is not None:
            self._stop_imu_live()
            return

        assert self._context.bus is not None
        source = self._context.create_imu_source()
        try:
            session = self._ensure_live_session()
        except ValueError as exc:
            self._append_log(str(exc));return
        source.bind(session)
        try:
            source.start(self._context.bus)
        except Exception as exc:  # noqa: BLE001 - 设备问题必须如实报告
            source.stop()
            self._context.imu_source = None
            self._finish_live_if_idle()
            self._context.logger.error("IMU 实时流启动失败（未进入 live 模式）：%s", exc)
            return

        self._imu_source = source
        self._imu_timer = QTimer(self)
        self._imu_timer.timeout.connect(self._on_imu_timer)
        self._imu_timer.start(50)
        self._imu_btn.setText("停止 IMU 实时流")
        self._session_label.setText(
            f"会话：{session.session_id[:8]}…（模式 live · IMU 实时流进行中）"
        )
        self._context.logger.info("IMU 实时流开始（live，来源 %s）", source.source_id)

    def _on_imu_timer(self) -> None:
        if self._imu_source is None or self._context.bus is None:
            return
        published = self._imu_source.publish_pending(self._context.bus)
        if published:
            self._context.logger.debug("发布 %d 条 IMU 姿态事件", published)

    def _stop_imu_live(self) -> None:
        if self._imu_timer is not None:
            self._imu_timer.stop()
            self._imu_timer = None
        if self._imu_source is not None:
            stats = self._imu_source.stats
            self._imu_source.stop()
            self._context.logger.info("IMU 实时流停止：%s", stats.describe())
            self._imu_source = None
        self._context.imu_source = None
        self._finish_live_if_idle()
        self._imu_btn.setText("启动 IMU 实时流")
        self._session_label.setText("会话：已结束（live）")

    # ---- 日志 ----
    def _append_log(self, line: str) -> None:
        self._log_view.appendPlainText(line)

    def closeEvent(self, event) -> None:
        self._stop_stream()
        if self._hud is not None:
            self._hud.close()
        if self._timer is not None:
            self._timer.stop()
        if self._imu_timer is not None:
            self._imu_timer.stop()
            self._imu_timer = None
        if self._audio_timer is not None:
            self._audio_timer.stop()
            self._audio_timer = None
        if self._replay_timer is not None:
            self._replay_timer.stop()
            self._replay_timer = None
        try:
            self._audio_visualizer.detach()
        except Exception:  # noqa: BLE001 - 关闭阶段不抛异常
            pass
        if self._imu_source is not None:
            try:
                self._imu_source.stop()
            except Exception:  # noqa: BLE001 - 关闭阶段不抛异常
                pass
            self._imu_source = None
        if self._context.doa_source is not None:
            try:
                self._context.doa_source.stop()
            except Exception:  # noqa: BLE001 - 关闭阶段不抛异常
                pass
            self._context.doa_source = None
        self._event_bridge.close()
        self._context.logger.removeHandler(self._log_handler)
        super().closeEvent(event)


def _qcolor(hex_color: str):
    from PySide6.QtGui import QColor

    return QColor(hex_color)
