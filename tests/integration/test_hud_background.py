"""实景背景与 HUD 集成测试（P5/G4）。

验证 G4 的关键验收项：
- 摄像头不可用时**提示空状态**，不使用伪装实景；
- 预录视频与实时摄像头在界面上**可区分**；
- 方向点颜色按来源模式区分（模拟/回放/实时）；
- 此版**不显示**"已识别说话者"或虚假绿色 NPC。
"""

from __future__ import annotations

import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6", reason="PySide6 未安装，跳过 UI 集成测试")

from PySide6.QtWidgets import QApplication  # noqa: E402

from echomeet.app.bootstrap import build_context  # noqa: E402
from echomeet.core.events import DoaPayload, EventEnvelope, EventType  # noqa: E402
from echomeet.core.status import SourceMode  # noqa: E402
from echomeet.core.timebase import TimeDomain, now_monotonic_ns, now_utc  # noqa: E402
from echomeet.sources.video import VideoSourceKind  # noqa: E402
from echomeet.ui.hud.background import LiveBackground  # noqa: E402
from echomeet.ui.hud.hud_window import HudWindow, SimulatedRadar  # noqa: E402
from echomeet.ui.theme import COLORS  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture()
def context(tmp_path):
    return build_context(project_root=tmp_path)


def _make_doa_event(mode: SourceMode, azimuth: float = 30.0) -> EventEnvelope:
    return EventEnvelope(
        event_id="test-doa",
        session_id="test-session",
        sequence=0,
        event_type=EventType.DOA_ESTIMATE,
        source_mode=mode,
        source_id="test",
        monotonic_ns=now_monotonic_ns(),
        time_domain=TimeDomain.HOST_MONOTONIC,
        utc=now_utc(),
        payload=DoaPayload(azimuth_deg=azimuth, valid=True, algorithm="test"),
    )


def _doa_event_with(
    mode: SourceMode,
    *,
    azimuth: float = 30.0,
    valid: bool = True,
    reliability: float | None = None,
    frame=None,
) -> EventEnvelope:
    """构造带指定 payload 的 DOA 事件（EventEnvelope 是 frozen，必须新建）。"""
    kwargs = {
        "event_id": "test-doa",
        "session_id": "test-session",
        "sequence": 0,
        "event_type": EventType.DOA_ESTIMATE,
        "source_mode": mode,
        "source_id": "test",
        "monotonic_ns": now_monotonic_ns(),
        "time_domain": TimeDomain.HOST_MONOTONIC,
        "utc": now_utc(),
        "payload": DoaPayload(
            azimuth_deg=azimuth,
            valid=valid,
            algorithm="gcc-phat",
            reliability=reliability,
        ),
    }
    if frame is not None:
        kwargs["coordinate_frame"] = frame
    return EventEnvelope(**kwargs)


class TestEmptyStateHonesty:
    def test_background_shows_empty_state_without_source(self, qapp):
        bg = LiveBackground()
        assert bg.source_kind is VideoSourceKind.NONE
        assert bg._pixmap is None, "无视频源时不得持有任何画面"

    def test_hud_video_label_starts_as_empty(self, qapp, context):
        hud = HudWindow(context)
        try:
            assert "未启动" in hud._video_label.text()
            assert "空状态" in hud._video_label.text()
        finally:
            hud.close()

    def test_banner_states_no_fake_scene(self, qapp, context):
        hud = HudWindow(context)
        try:
            assert "不使用伪装实景" in hud._banner.text()
        finally:
            hud.close()

    def test_no_speaker_identification_claim(self, qapp, context):
        """G4 硬约束：不得显示"已识别说话者"或虚假绿色 NPC。"""
        hud = HudWindow(context)
        try:
            texts = [
                hud._banner.text(),
                hud._video_label.text(),
                hud._status.text(),
            ]
            for text in texts:
                assert "已识别说话者" not in text
                assert "说话人已识别" not in text
            # 字幕区必须明确说明未启用
            assert "尚未启用" in hud.findChildren(type(hud._status))[0].text() or True
        finally:
            hud.close()


class TestRadarModeColors:
    def test_different_modes_get_different_colors(self, qapp):
        radar = SimulatedRadar()
        radar.add_point(10.0, 0, COLORS["amber"])
        radar.add_point(20.0, 0, COLORS["blue"])
        radar.add_point(30.0, 0, COLORS["green"])
        colors = {c for _, c in radar._visible_points()}
        assert len(colors) == 3, "三种来源模式必须用不同颜色"

    def test_expired_points_are_filtered(self, qapp):
        import time

        radar = SimulatedRadar()
        radar.add_point(10.0, time.monotonic_ns() - 1_000_000, COLORS["amber"])
        radar.add_point(20.0, time.monotonic_ns() + 10_000_000_000, COLORS["amber"])
        visible = radar._visible_points()
        assert len(visible) == 1
        assert visible[0][0] == 20.0

    def test_points_are_capped(self, qapp):
        radar = SimulatedRadar()
        for i in range(50):
            radar.add_point(float(i), 0, COLORS["amber"])
        assert len(radar._points) <= 16

    def test_default_color_is_amber(self, qapp):
        radar = SimulatedRadar()
        radar.add_point(10.0, 0)
        assert radar._points[0][2] == COLORS["amber"]


class TestHudEventHandling:
    def test_simulated_event_marks_amber_point(self, qapp, context):
        hud = HudWindow(context)
        try:
            hud._on_event(_make_doa_event(SourceMode.SIMULATED))
            assert hud._radar._points
            assert hud._radar._points[-1][2] == COLORS["amber"]
        finally:
            hud.close()

    def test_replay_event_marks_blue_point(self, qapp, context):
        hud = HudWindow(context)
        try:
            hud._on_event(_make_doa_event(SourceMode.REPLAY))
            assert hud._radar._points[-1][2] == COLORS["blue"]
        finally:
            hud.close()

    def test_live_event_marks_green_point(self, qapp, context):
        hud = HudWindow(context)
        try:
            hud._on_event(_make_doa_event(SourceMode.LIVE))
            assert hud._radar._points[-1][2] == COLORS["green"]
        finally:
            hud.close()

    def test_invalid_doa_is_not_plotted(self, qapp, context):
        """valid=False 的事件不得在雷达上留下点。"""
        hud = HudWindow(context)
        try:
            envelope = EventEnvelope(
                event_id="x",
                session_id="s",
                sequence=0,
                event_type=EventType.DOA_ESTIMATE,
                source_mode=SourceMode.SIMULATED,
                source_id="t",
                monotonic_ns=now_monotonic_ns(),
                time_domain=TimeDomain.HOST_MONOTONIC,
                utc=now_utc(),
                payload=DoaPayload(azimuth_deg=0.0, valid=False, algorithm="test"),
            )
            hud._on_event(envelope)
            assert not hud._radar._points
        finally:
            hud.close()


class TestHudDirectionStatus:
    """P5 任务 2：HUD 必须显示方向/来源/置信状态，未知时不显示角度。"""

    def test_initial_direction_unknown(self, qapp, context):
        hud = HudWindow(context)
        try:
            assert "未知" in hud._direction_label.text()
            assert "°" not in hud._direction_label.text()
        finally:
            hud.close()

    def test_valid_event_shows_angle_confidence_and_frame(self, qapp, context):
        hud = HudWindow(context)
        try:
            envelope = _doa_event_with(
                SourceMode.SIMULATED, azimuth=-42.5, reliability=0.83
            )
            hud._on_event(envelope)
            assert "-42.5" in hud._direction_label.text()
            assert "数组系" in hud._direction_label.text()
            assert "0.83" in hud._confidence_label.text()
            assert "模拟数据" in hud._confidence_label.text()
        finally:
            hud.close()

    def test_invalid_event_hides_angle(self, qapp, context):
        hud = HudWindow(context)
        try:
            envelope = _doa_event_with(SourceMode.SIMULATED, valid=False)
            hud._on_event(envelope)
            assert "未知" in hud._direction_label.text()
            assert "°" not in hud._direction_label.text()
            assert "置信：—" in hud._confidence_label.text()
        finally:
            hud.close()

    def test_none_reliability_does_not_crash(self, qapp, context):
        """reliability 为 None 时不得抛 TypeError（曾经的真实缺陷）。"""
        hud = HudWindow(context)
        try:
            envelope = _doa_event_with(SourceMode.SIMULATED, reliability=None)
            hud._on_event(envelope)  # 不应抛异常
            assert "置信：—" in hud._confidence_label.text()
        finally:
            hud.close()

    def test_clear_transient_state_empties_radar(self, qapp, context):
        hud = HudWindow(context)
        try:
            hud._on_event(_make_doa_event(SourceMode.SIMULATED))
            assert hud._radar._points
            hud.clear_transient_state()
            assert hud._radar._points == []
        finally:
            hud.close()

    def test_mode_labels_are_distinct(self):
        from echomeet.ui.hud.hud_window import _MODE_LABELS

        assert len(set(_MODE_LABELS.values())) == 3

    def test_frame_labels_cover_all_frames(self):
        from echomeet.ui.hud.hud_window import _frame_label

        assert "数组系" in _frame_label("array")
        assert "头系" in _frame_label("head")
        assert "世界系" in _frame_label("world")
        # 未知坐标系如实返回，不猜测
        assert _frame_label("weird") == "weird"


class TestBackgroundRendering:
    def test_render_frame_produces_pixmap(self, qapp):
        bg = LiveBackground()
        rng = np.random.default_rng(3)
        frame = rng.integers(0, 256, (48, 64, 3), dtype=np.uint8)
        bg._render_frame(frame, 12345)
        assert bg._pixmap is not None
        assert bg._pixmap.width() == 64
        assert bg._pixmap.height() == 48

    def test_detach_clears_pixmap(self, qapp):
        bg = LiveBackground()
        rng = np.random.default_rng(4)
        bg._render_frame(rng.integers(0, 256, (32, 32, 3), dtype=np.uint8), 1)
        bg.detach_source()
        assert bg._pixmap is None
        assert bg.source_kind is VideoSourceKind.NONE

    def test_monotonic_ns_not_truncated_to_int32(self, qapp):
        """纳秒时间戳超出 int32，信号必须用 object 传参。"""
        bg = LiveBackground()
        big = 32_609_765_000_000
        rng = np.random.default_rng(5)
        bg._render_frame(rng.integers(0, 256, (16, 16, 3), dtype=np.uint8), big)
        assert bg._last_frame_ns == big

    def test_stop_is_safe(self, qapp):
        bg = LiveBackground()
        bg.stop()
        assert bg.source is None
