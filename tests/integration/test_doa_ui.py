"""方向估计 UI 集成测试（P4/G3）。

验证控制台的方向估计面板在真实事件流下的行为：
- 启动/停止按钮状态与源生命周期一致；
- 收到有效 DOA 事件时标签显示**完整溯源信息**（模式/坐标系/算法/标定）；
- 收到 unknown 事件时显示"未知"，不显示伪造角度；
- 会话结束时自动停止 DOA 源。

全部使用合成音频，不涉及硬件。UI 以 offscreen 方式运行。
"""

from __future__ import annotations

import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6", reason="PySide6 未安装，跳过 UI 集成测试")

from PySide6.QtWidgets import QApplication  # noqa: E402

from echomeet.algorithms.doa.synth import synth_multichannel, synth_silence  # noqa: E402
from echomeet.app.bootstrap import build_context  # noqa: E402
from echomeet.core.events import AudioPayload, EventEnvelope, EventType  # noqa: E402
from echomeet.core.status import SourceMode  # noqa: E402
from echomeet.core.timebase import TimeDomain, now_monotonic_ns, now_utc  # noqa: E402
from echomeet.ui.console.main_window import ConsoleWindow  # noqa: E402
from echomeet.ui.hud.hud_window import HudWindow  # noqa: E402

FS = 16000


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture()
def context(tmp_path):
    return build_context(project_root=tmp_path)


def _feed_audio(context, data, channel_count=None):
    """把 PCM 放进 registry 并发布 AUDIO_FRAME。"""
    # 应用默认按 USB 六通道布局接入，四轨合成数据放到 raw 通道。
    if data.shape[1] == 4:
        import numpy as np
        full = np.zeros((len(data),context.settings.audio.channels),dtype=data.dtype)
        for col, channel in enumerate(context.settings.audio.raw_channels):
            full[:,channel-1] = data[:,col]
        data = full
    buffer_id = context.buffers.put(data)
    mono = now_monotonic_ns()
    context.bus.publish(
        EventEnvelope(
            event_id="ui-audio",
            session_id=context.sessions.active.session_id,
            sequence=0,
            event_type=EventType.AUDIO_FRAME,
            source_mode=context.sessions.active.mode,
            source_id="ui:test",
            monotonic_ns=mono,
            time_domain=TimeDomain.DEVICE_AUDIO,
            utc=now_utc(),
            payload=AudioPayload(
                buffer_id=buffer_id,
                channel_count=channel_count or int(data.shape[-1]),
                sample_rate_hz=FS,
                sample_count=int(data.shape[0]),
            ),
        )
    )
    return mono


def _pump(app, predicate, timeout_s=3.0):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    return False


def test_esp32_controls_feed_existing_radar_and_caption(qapp, tmp_path, monkeypatch):
    import logging
    import numpy as np
    from PySide6.QtCore import QPointF, QSettings

    from echomeet.app.bootstrap import AppContext
    from echomeet.core.settings import Settings
    from echomeet.sources.bus import EventBus
    from echomeet.sources.esp32_speech import Esp32Speech, parse_direction
    from echomeet.ui.console import main_window

    context = AppContext(Settings(project_root=tmp_path), logging.getLogger(__name__), SourceMode.SIMULATED)
    context.attach_bus(EventBus(context.sessions))
    settings = QSettings(str(tmp_path / "display.ini"), QSettings.Format.IniFormat)
    monkeypatch.setattr(main_window, "QSettings", lambda *_: settings)

    def start(source):
        direction = "1387 ms | az +23 el +0 | conf 82% res 0 mm | OK 1/1 | rms -25 -32 | yaw +0 | 镜像 +157"
        source.updates.put(("direction", parse_direction(direction.encode("utf-8"))))
        source.updates.put(("caption", "你好，声遇。"))
        source._waveforms.append(np.tile([0.05, -0.02], (512, 1)))

    monkeypatch.setattr(Esp32Speech, "start", start)
    window = ConsoleWindow(context)
    hud = HudWindow(context)
    window.attach_hud(hud)
    try:
        window._speech_port.setText("COM5")
        window._speech_btn.click()
        assert _pump(qapp, lambda: "-23.0° / -157.0°" in hud._direction_label.text())
        assert "前后待定" in hud._direction_label.text()
        assert [angle for angle, _ in hud._radar._visible_points()] == [-23, -157]
        assert window._doa_plot._mirror_array_deg == -157
        assert window._doa_plot._angle_point(QPointF(0, 0), 50, 90).x() == -50
        assert hud._caption.text() == "你好，声遇。"
        assert "ESP32 双麦" in hud._caption_source.text()
        assert context.sessions.active.mode is SourceMode.LIVE
        window._speech_waveform_btn.click()
        assert window._tabs.currentIndex() == 0
        assert window._waveform_stack.currentWidget() is window._board_waveform
        assert window._board_waveform.channel_count == 2
        assert window._board_waveform._comparison_labels == ("M0 · 支架左", "M1 · 支架右")
        assert [track[-1] for track in window._board_waveform._channels] == [0.05, -0.02]

        # Closing just the HUD must not strand its direction subscription.
        hud.close()
        window._toggle_hud()
        assert hud.isVisible()
        new_direction = "1587 ms | az -35 el +0 | conf 82% res 0 mm | OK 1/1 | rms -25 -32 | yaw +0 | 镜像 +215"
        window._speech.updates.put(("direction", parse_direction(new_direction.encode("utf-8"))))
        assert _pump(qapp, lambda: "+35.0° / +145.0°" in hud._direction_label.text())
        assert [angle for angle, _ in hud._radar._visible_points()] == [35, 145]
        assert hud._refresh_timer.isActive()

        window._speech_reverse.setChecked(True)
        window._speech.updates.put(("direction", parse_direction(new_direction.encode("utf-8"))))
        assert _pump(qapp, lambda: "-35.0° / -145.0°" in hud._direction_label.text())
        assert window._doa_plot._mirror_array_deg == -145
        assert settings.value("esp32/reverse_left_right", type=bool)
        assert window._board_waveform._comparison_labels == ("M0 · 支架右", "M1 · 支架左")
        assert [track[-1] for track in window._board_waveform._channels] == [0.05, -0.02]

        window._speech_btn.click()
        assert window._waveform_stack.currentWidget() is window._waveform
        assert not window._board_waveform.has_data()
        assert hud._caption.text() == ""
        assert context.sessions.active is None
    finally:
        window.close()
        hud.close()


class TestDoaPanel:
    def test_starts_and_stops(self, qapp, context):
        window = ConsoleWindow(context)
        try:
            context.start_session(SourceMode.SIMULATED, "UI 测试")
            window._toggle_doa_source()
            assert window._doa_start_btn.isEnabled() is False
            assert window._doa_stop_btn.isEnabled() is True
            assert context.doa_source is not None

            window._stop_doa_source()
            assert window._doa_start_btn.isEnabled() is True
            assert window._doa_stop_btn.isEnabled() is False
            assert "已停止" in window._doa_stats_label.text()
        finally:
            window.close()

    def test_requires_active_session(self, qapp, context):
        """无会话时点击启动必须提示而不是崩溃。"""
        window = ConsoleWindow(context)
        try:
            window._toggle_doa_source()
            assert context.doa_source is None
            assert window._doa_start_btn.isEnabled() is True
        finally:
            window.close()

    def test_valid_event_shows_full_provenance(self, qapp, context):
        window = ConsoleWindow(context)
        try:
            context.start_session(SourceMode.SIMULATED, "UI 测试")
            window._toggle_doa_source()
            window._doa_label.setText("")
            _feed_audio(context, synth_multichannel(context.doa_geometry, 30, FS, seconds=0.4, seed=77))
            assert _pump(
                qapp,
                lambda: "最近方向估计：" in window._doa_label.text()
                and "等待事件" not in window._doa_label.text(),
            )
            text = window._doa_label.text()
            assert "simulated" in text, "必须标注来源模式"
            assert "array" in text, "必须标注坐标系"
            assert "gcc-phat" in text, "必须标注算法版本"
            assert "sim-calib-linear" in text, "必须标注合成标定 ID"
            assert "可靠性" in text
        finally:
            window.close()

    def test_unknown_event_shows_no_angle(self, qapp, context):
        window = ConsoleWindow(context)
        try:
            context.start_session(SourceMode.SIMULATED, "UI 测试")
            window._toggle_doa_source()
            _feed_audio(context, synth_silence(context.doa_geometry, FS, 0.3))
            assert _pump(
                qapp,
                lambda: "未知" in window._doa_label.text(),
            )
            text = window._doa_label.text()
            assert "°" not in text, "unknown 时不得显示任何角度数字"
            assert "不输出猜测值" in text
        finally:
            window.close()

    def test_session_end_stops_doa_source(self, qapp, context):
        window = ConsoleWindow(context)
        try:
            context.start_session(SourceMode.SIMULATED, "UI 测试")
            window._toggle_doa_source()
            assert context.doa_source._worker is not None
            window._stop_stream()
            assert window._doa_start_btn.isEnabled() is True
            assert window._doa_stop_btn.isEnabled() is False
            assert context.sessions.active is None
        finally:
            window.close()

    def test_compensation_toggle_does_not_create_source(self, qapp, context):
        """仅切换补偿开关不应提前创建 DOA 源。"""
        window = ConsoleWindow(context)
        try:
            window._doa_comp_btn.setChecked(False)
            assert context.doa_source is None
            assert "关" in window._doa_comp_btn.text()
        finally:
            window.close()


class TestBannerHonesty:
    def test_banner_mentions_g1_g2_g3(self, qapp, context):
        window = ConsoleWindow(context)
        try:
            text = window._banner.text()
            assert "G1" in text and "G2" in text and "G3" in text
            assert "未实测" in text
        finally:
            window.close()

    def test_title_mentions_p5(self, qapp, context):
        """控制台标题标明当前阶段（P5 专业控制台）。"""
        window = ConsoleWindow(context)
        try:
            assert "P5" in window.windowTitle()
        finally:
            window.close()
