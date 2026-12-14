"""页面层测试（P5/P6/P7 UI 组件）。

覆盖：
- 实时绘图（波形/频谱/DOA/IMU）的空状态与数据更新
- 参数面板的**即时生效 vs 需重启**分流
- 实验面板的授权门控、列表、回放控件
- 标定面板的未验证标注与按钮禁用
- 隐私面板的"未登录"真实状态
- 控制台标签页装配与事件分发

诚实性是这些测试的重点：**空数据不得画成有数据**，
**未接入硬件不得显示为可用**，**未标注真值不得出现误差数字**。
"""

from __future__ import annotations

import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6", reason="PySide6 未安装，跳过 UI 测试")

from PySide6.QtWidgets import QApplication  # noqa: E402

from echomeet.algorithms.doa.geometry import linear_array  # noqa: E402
from echomeet.core.events import DoaPayload, EventEnvelope, EventType  # noqa: E402
from echomeet.core.status import SourceMode  # noqa: E402
from echomeet.core.timebase import TimeDomain, now_monotonic_ns, now_utc  # noqa: E402
from echomeet.ui.widgets.calibration_panel import CalibrationPanel  # noqa: E402
from echomeet.ui.widgets.experiment_panel import ExperimentPanel  # noqa: E402
from echomeet.ui.widgets.parameter_panel import (  # noqa: E402
    DEFAULT_PARAMS,
    ParameterPanel,
    ParamScope,
)
from echomeet.ui.widgets.plots import (  # noqa: E402
    DoaPolarPlot,
    ImuPosePlot,
    SpectrumPlot,
    StatusLamp,
    WaveformPlot,
)
from echomeet.ui.widgets.privacy_panel import (  # noqa: E402
    PermissionGate,
    PrivacyPanel,
    PrivacySettings,
)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


class TestWaveformPlot:
    def test_empty_state_by_default(self, qapp):
        plot = WaveformPlot()
        assert plot.has_data() is False

    def test_push_samples_sets_data(self, qapp):
        plot = WaveformPlot()
        plot.configure(4, 16000)
        plot.push_samples(np.zeros((256, 4)))
        assert plot.has_data() is True
        assert plot.channel_count == 4

    def test_mono_input_is_reshaped(self, qapp):
        plot = WaveformPlot()
        plot.push_samples(np.zeros(128))
        assert plot.channel_count == 1
        assert plot.has_data() is True

    def test_clear_returns_to_empty(self, qapp):
        plot = WaveformPlot()
        plot.push_samples(np.zeros((64, 2)))
        plot.clear()
        assert plot.has_data() is False

    def test_buffer_is_bounded(self, qapp):
        plot = WaveformPlot()
        plot.configure(2, 16000)
        for _ in range(20):
            plot.push_samples(np.zeros((256, 2)))
        # 每通道最多保留 512 点，不得无限增长
        assert all(len(ch) <= 512 for ch in plot._channels)

    def test_empty_array_ignored(self, qapp):
        plot = WaveformPlot()
        plot.push_samples(np.zeros((0, 2)))
        assert plot.has_data() is False

    def test_gain_is_clamped(self, qapp):
        plot = WaveformPlot()
        plot.set_gain(0.0)
        assert plot._gain >= 0.01


class TestSpectrumPlot:
    def test_empty_state(self, qapp):
        assert SpectrumPlot().has_data() is False

    def test_push_spectrum(self, qapp):
        plot = SpectrumPlot()
        plot.push_spectrum(np.linspace(-90, -10, 512), peak_freq_hz=1000.0)
        assert plot.has_data() is True
        assert plot.peak_frequency_hz == 1000.0

    def test_long_spectrum_downsampled(self, qapp):
        plot = SpectrumPlot()
        plot.push_spectrum(np.zeros(4096))
        assert len(plot._magnitudes) == 128

    def test_clear(self, qapp):
        plot = SpectrumPlot()
        plot.push_spectrum(np.zeros(64))
        plot.clear()
        assert plot.has_data() is False


class TestDoaPolarPlot:
    def test_empty_state(self, qapp):
        assert DoaPolarPlot().has_data() is False

    def test_valid_estimate(self, qapp):
        plot = DoaPolarPlot()
        plot.push_estimate(array_deg=-30.0, confidence=0.8)
        assert plot.has_data() is True

    def test_invalid_estimate_marked(self, qapp):
        plot = DoaPolarPlot()
        plot.push_estimate(array_deg=None, valid=False)
        assert plot.has_data() is True
        assert plot._valid is False

    def test_clear(self, qapp):
        plot = DoaPolarPlot()
        plot.push_estimate(array_deg=10.0)
        plot.clear()
        assert plot.has_data() is False
        assert plot._valid is False


class TestImuPosePlot:
    def test_empty_state(self, qapp):
        assert ImuPosePlot().has_data() is False

    def test_push_pose(self, qapp):
        plot = ImuPosePlot()
        plot.push_pose(roll_deg=1.0, pitch_deg=2.0, yaw_deg=3.0, age_ms=50)
        assert plot.has_data() is True
        assert plot._values["yaw"] == 3.0

    def test_stale_age_recorded(self, qapp):
        plot = ImuPosePlot()
        plot.push_pose(roll_deg=0, pitch_deg=0, yaw_deg=0, age_ms=500)
        assert plot._age_ms == 500

    def test_clear(self, qapp):
        plot = ImuPosePlot()
        plot.push_pose(roll_deg=1, pitch_deg=1, yaw_deg=1)
        plot.clear()
        assert plot.has_data() is False


class TestStatusLamp:
    def test_state_text(self, qapp):
        lamp = StatusLamp("会话")
        lamp.set_state("运行中", "#6FD3BC")
        assert lamp.state_text == "运行中"
        assert "会话" in lamp.toolTip()


class TestParameterPanel:
    def test_live_param_applies_immediately(self, qapp):
        panel = ParameterPanel()
        received = []
        panel.param_changed.connect(lambda k, v: received.append((k, v)))
        panel.set_value("display_gain", 3.0)
        assert ("display_gain", 3.0) in received
        assert panel.has_pending() is False

    def test_restart_param_is_pending_not_applied(self, qapp):
        panel = ParameterPanel()
        received = []
        applied = []
        panel.param_changed.connect(lambda k, v: received.append((k, v)))
        panel.apply_requested.connect(applied.append)
        panel.set_value("frame_length", 2048)
        assert panel.has_pending() is True
        assert received == [], "需重启参数不得走即时生效通道"
        assert applied == []

    def test_pending_notice_text(self, qapp):
        panel = ParameterPanel()
        panel.set_value("frame_length", 2048)
        notice = panel.notice_text()
        assert "尚未生效" in notice
        assert "重新启动" in notice

    def test_apply_clears_pending(self, qapp):
        panel = ParameterPanel()
        applied = []
        panel.apply_requested.connect(applied.append)
        panel.set_value("frame_length", 2048)
        panel._on_apply()
        assert applied and applied[0]["frame_length"] == 2048
        assert panel.has_pending() is False

    def test_live_handler_registered(self, qapp):
        panel = ParameterPanel()
        seen = []
        panel.register_live_handler("display_gain", seen.append)
        panel.set_value("display_gain", 5.0)
        assert seen == [5.0]

    def test_all_values_snapshot(self, qapp):
        panel = ParameterPanel()
        values = panel.all_values()
        assert values["frame_length"] == 1024
        assert values["algorithm"] == "gcc-phat"

    def test_reset_to_defaults(self, qapp):
        panel = ParameterPanel()
        panel.set_value("frame_length", 4096)
        panel.reset_to_defaults()
        assert panel.all_values()["frame_length"] == 1024

    def test_scope_split_is_correct(self):
        live = {s.key for s in DEFAULT_PARAMS if s.scope is ParamScope.LIVE}
        restart = {s.key for s in DEFAULT_PARAMS if s.scope is ParamScope.RESTART_REQUIRED}
        assert live and restart
        assert not (live & restart), "同一参数不能既是即时又是需重启"


class TestCalibrationPanel:
    def test_synthetic_geometry_marked_unverified(self, qapp):
        panel = CalibrationPanel(geometry=linear_array(0.04, 4))
        assert "sim-calib-linear" in panel.calib_id_text
        assert "未验证" in panel.verified_text

    def test_geometry_rows_shown(self, qapp):
        panel = CalibrationPanel(geometry=linear_array(0.04, 4))
        assert panel._geometry_table.rowCount() == 4

    def test_calibration_buttons_disabled_without_hardware(self, qapp):
        panel = CalibrationPanel(geometry=linear_array(0.04, 4))
        gates = panel.can_calibrate()
        assert all(v is False for v in gates.values())

    def test_action_log_states_real_status(self, qapp):
        panel = CalibrationPanel(geometry=linear_array(0.04, 4))
        log = panel.action_log_text
        assert "未接入" in log
        assert "不会" in log  # 不生成占位标定数据

    def test_channel_roles_shown_as_pending(self, qapp):
        panel = CalibrationPanel(geometry=linear_array(0.04, 4))
        assert panel._channel_table.rowCount() > 0
        item = panel._channel_table.item(0, 2)
        assert item is not None and "待实测" in item.text()


class TestPrivacyPanel:
    def test_account_state_is_honest(self, qapp):
        panel = PrivacyPanel()
        assert "未登录" in panel.account_text
        assert "未实现" in panel.account_text

    def test_login_disabled(self, qapp):
        panel = PrivacyPanel()
        assert panel._login_btn.isEnabled() is False

    def test_permission_gate_denies_everything(self, qapp):
        gate = PermissionGate()
        assert gate.can("开始录制原始音频") is False
        assert "未实现" in gate.reason("开始录制原始音频")

    def test_permission_summary_lists_actions(self, qapp):
        panel = PrivacyPanel()
        assert "❌" in panel.permission_text

    def test_settings_round_trip(self, tmp_path):
        path = tmp_path / "privacy.json"
        settings = PrivacySettings(research_mode=True, recording_authorized=False)
        settings.save(path)
        loaded = PrivacySettings.load(path)
        assert loaded.research_mode is True
        assert loaded.recording_authorized is False

    def test_missing_settings_file_gives_defaults(self, tmp_path):
        loaded = PrivacySettings.load(tmp_path / "nope.json")
        assert loaded.research_mode is False

    def test_corrupt_settings_file_gives_defaults(self, tmp_path):
        path = tmp_path / "privacy.json"
        path.write_text("{not json", encoding="utf-8")
        assert PrivacySettings.load(path).research_mode is False


class TestExperimentPanel:
    def _panel(self, qapp, tmp_path):
        from echomeet.core.session import SessionManager
        from echomeet.experiments.service import ExperimentService
        from echomeet.sources.bus import EventBus

        sessions = SessionManager()
        bus = EventBus(sessions)
        service = ExperimentService(tmp_path / "experiments", sessions, bus)
        return ExperimentPanel(service), service, sessions

    def test_unauthorized_note_is_explicit(self, qapp, tmp_path):
        panel, _, _ = self._panel(qapp, tmp_path)
        assert "不会" in panel.persistence_note_text
        assert "持久化" in panel.persistence_note_text

    def test_authorized_note_changes(self, qapp, tmp_path):
        panel, _, _ = self._panel(qapp, tmp_path)
        panel._auth_research.setChecked(True)
        panel._auth_record.setChecked(True)
        assert "会" in panel.persistence_note_text
        assert "不会" not in panel.persistence_note_text

    def test_start_and_stop_experiment(self, qapp, tmp_path):
        panel, service, sessions = self._panel(qapp, tmp_path)
        sessions.start_session(mode=SourceMode.LIVE)
        panel._on_start()
        assert panel._start_btn.isEnabled() is False
        panel._on_stop()
        assert panel._start_btn.isEnabled() is True
        assert "已完成" in panel.record_status_text

    def test_experiment_list_shows_truth_column(self, qapp, tmp_path):
        panel, service, sessions = self._panel(qapp, tmp_path)
        sessions.start_session(mode=SourceMode.LIVE)
        panel._on_start()
        panel._on_stop()
        assert panel._table.rowCount() == 1
        truth_item = panel._table.item(0, 3)
        assert truth_item.text() == "无"  # 未标注真值

    def test_no_audio_persisted_without_authorization(self, qapp, tmp_path):
        panel, service, sessions = self._panel(qapp, tmp_path)
        sessions.start_session(mode=SourceMode.LIVE)
        panel._on_start()
        manifest = service.stop_experiment()
        assert manifest.entry_by_kind("audio") == []

    def test_replay_controls_start_disabled(self, qapp, tmp_path):
        panel, _, _ = self._panel(qapp, tmp_path)
        assert panel._pause_btn.isEnabled() is False
        assert panel._slider.isEnabled() is False

    def test_report_view_empty_without_experiment(self, qapp, tmp_path):
        panel, _, _ = self._panel(qapp, tmp_path)
        placeholder = panel._report_view.placeholderText()
        assert "未验证" in placeholder
        assert "不显示" in placeholder


class TestConsoleAssembly:
    def test_all_tabs_present(self, qapp, tmp_path):
        from echomeet.app.bootstrap import build_context
        from echomeet.ui.console.main_window import ConsoleWindow

        context = build_context(project_root=tmp_path)
        window = ConsoleWindow(context)
        try:
            titles = [window._tabs.tabText(i) for i in range(window._tabs.count())]
            assert titles == [
                "实时监视",
                "设备与探测",
                "算法参数",
                "实验与回放",
                "标定",
                "隐私与账户",
                "日志",
            ]
        finally:
            window.close()

    def test_monitor_plots_start_empty(self, qapp, tmp_path):
        from echomeet.app.bootstrap import build_context
        from echomeet.ui.console.main_window import ConsoleWindow

        context = build_context(project_root=tmp_path)
        window = ConsoleWindow(context)
        try:
            assert window._waveform.has_data() is False
            assert window._spectrum.has_data() is False
            assert window._doa_plot.has_data() is False
            assert window._imu_plot.has_data() is False
        finally:
            window.close()

    def test_doa_event_feeds_polar_plot(self, qapp, tmp_path):
        from echomeet.app.bootstrap import build_context
        from echomeet.ui.console.main_window import ConsoleWindow

        context = build_context(project_root=tmp_path)
        window = ConsoleWindow(context)
        try:
            envelope = EventEnvelope(
                event_id="e",
                session_id="s",
                sequence=0,
                event_type=EventType.DOA_ESTIMATE,
                source_mode=SourceMode.SIMULATED,
                source_id="sim",
                monotonic_ns=now_monotonic_ns(),
                time_domain=TimeDomain.HOST_MONOTONIC,
                utc=now_utc(),
                payload=DoaPayload(
                    azimuth_deg=25.0,
                    valid=True,
                    algorithm="sim",
                    reliability=0.9,
                ),
            )
            window._on_event(envelope)
            assert window._doa_plot.has_data() is True
            assert "25.0" in window._doa_label.text() or "+25.0" in window._doa_label.text()
        finally:
            window.close()

    def test_invalid_doa_shows_no_angle(self, qapp, tmp_path):
        from echomeet.app.bootstrap import build_context
        from echomeet.ui.console.main_window import ConsoleWindow

        context = build_context(project_root=tmp_path)
        window = ConsoleWindow(context)
        try:
            envelope = EventEnvelope(
                event_id="e",
                session_id="s",
                sequence=0,
                event_type=EventType.DOA_ESTIMATE,
                source_mode=SourceMode.SIMULATED,
                source_id="sim",
                monotonic_ns=now_monotonic_ns(),
                time_domain=TimeDomain.HOST_MONOTONIC,
                utc=now_utc(),
                payload=DoaPayload(azimuth_deg=0.0, valid=False, algorithm="sim"),
            )
            window._on_event(envelope)
            assert "未知" in window._doa_label.text()
            assert "°" not in window._doa_label.text()
        finally:
            window.close()
