"""双窗口共享同一事件流测试（P1 验收项）。

验证：控制台与 HUD 订阅同一个 EventBus，收到完全一致的事件序列
（event_id / session_id 不变）；模拟事件全部标注 simulated。
"""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6", reason="PySide6 未安装，跳过 UI 集成测试")

from PySide6.QtWidgets import QApplication  # noqa: E402

from echomeet.app.bootstrap import build_context  # noqa: E402
from echomeet.core.events import EventType  # noqa: E402
from echomeet.core.status import SourceMode  # noqa: E402
from echomeet.sources.scenarios import demo_stream, fixed_single_source  # noqa: E402
from echomeet.sources.simulated import SimulatedSource  # noqa: E402
from echomeet.ui.console.main_window import ConsoleWindow  # noqa: E402
from echomeet.ui.hud.hud_window import HudWindow  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture()
def context(tmp_path):
    return build_context(project_root=tmp_path)


def test_both_windows_receive_identical_events(qapp, context):
    """同一事件流：两个窗口收到相同 event_id/session_id 序列。"""
    console = ConsoleWindow(context)
    hud = HudWindow(context)
    console_seen: list = []
    hud_seen: list = []
    # 两个窗口都通过各自的 QtEventBridge 信号订阅同一总线
    console._event_bridge.event_received.connect(lambda e: console_seen.append(e))
    hud._event_bridge.event_received.connect(lambda e: hud_seen.append(e))

    session = context.start_session(SourceMode.SIMULATED, note="集成测试")
    source = SimulatedSource(fixed_single_source(frames=3), "sim:integration")
    source.bind(session)
    source.run_all(context.bus)
    qapp.processEvents()

    try:
        assert len(console_seen) == 6
        assert len(hud_seen) == 6
        assert [e.event_id for e in console_seen] == [e.event_id for e in hud_seen]
        assert all(e.session_id == session.session_id for e in console_seen + hud_seen)
        assert all(e.source_mode is SourceMode.SIMULATED for e in console_seen)
    finally:
        context.end_session()
        hud.close()
        console.close()


def test_console_counters_update_via_qt_bridge(qapp, context):
    """控制台计数面板通过 Qt 信号更新（同线程直连）。"""
    console = ConsoleWindow(context)
    try:
        session = context.start_session(SourceMode.SIMULATED, note="计数测试")
        source = SimulatedSource(demo_stream(), "sim:count")
        source.bind(session)
        source.run_all(context.bus)
        qapp.processEvents()

        counts = console._event_counts
        assert counts[EventType.AUDIO_FRAME.value] == 10
        assert counts[EventType.IMU_POSE.value] == 10
        assert counts[EventType.DOA_ESTIMATE.value] == 10
        assert counts[EventType.CAMERA_FRAME_REF.value] == 1
        # 最近 DOA 面板必须标注"非实测"
        assert "simulated" in console._doa_label.text()
        assert "°" in console._doa_label.text()
    finally:
        context.end_session()
        console.close()


def test_hud_radar_receives_simulated_doa(qapp, context):
    hud = HudWindow(context)
    try:
        session = context.start_session(SourceMode.SIMULATED, note="雷达测试")
        source = SimulatedSource(demo_stream(), "sim:radar")
        source.bind(session)
        source.run_all(context.bus)
        qapp.processEvents()
        assert len(hud._radar._points) > 0
        visible = hud._radar._visible_points()
        assert len(visible) > 0  # 模拟事件 TTL 内可见
    finally:
        context.end_session()
        hud.close()


def test_session_buttons_lifecycle(qapp, context):
    """开始/结束会话按钮驱动完整生命周期。"""
    console = ConsoleWindow(context)
    try:
        console._start_simulated_stream()
        assert context.sessions.active is not None
        assert context.sessions.active.mode is SourceMode.SIMULATED
        console._stop_stream()
        assert context.sessions.active is None
        assert "已结束" in console._session_label.text()
    finally:
        console.close()
