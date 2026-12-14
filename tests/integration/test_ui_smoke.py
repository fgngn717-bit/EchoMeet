"""双窗口 offscreen 冒烟测试（无需显示器与硬件）。

运行前设置 QT_QPA_PLATFORM=offscreen；PySide6 缺失时跳过。
"""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6", reason="PySide6 未安装，跳过 UI 冒烟测试")

from PySide6.QtWidgets import QApplication  # noqa: E402

from echomeet.app.bootstrap import build_context  # noqa: E402
from echomeet.ui.console.main_window import ConsoleWindow  # noqa: E402
from echomeet.ui.hud.hud_window import HudWindow  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture()
def context(tmp_path):
    return build_context(project_root=tmp_path)


def test_console_shows_simulated_banner_and_devices(qapp, context):
    window = ConsoleWindow(context)
    try:
        banner = window._banner.text()
        assert "SIMULATED" in banner
        assert "未实测" in banner
        assert window._table.rowCount() == 3
        rows = {
            window._table.item(row, 0).text(): window._table.item(row, 1).text()
            for row in range(3)
        }
        # 声学设备本机未接入 → 绝不能显示为可用
        audio_status = next(v for k, v in rows.items() if "麦克风" in k)
        imu_status = next(v for k, v in rows.items() if "IMU" in k)
        camera_status = rows["摄像头"]
        assert audio_status not in {"READY", "STREAMING"}
        assert imu_status not in {"READY", "STREAMING"}
        # 摄像头按真实枚举结果报告（P5 起本机可读，属实测事实）
        assert camera_status in {"READY", "NOT_CONNECTED", "NOT_FOUND", "ERROR", "NOT_VERIFIED"}
        assert "未开始" in window._session_label.text()
    finally:
        window.close()


def test_hud_shows_empty_state(qapp, context):
    """HUD 未启动视频源时必须显示空状态，不画任何伪画面。"""
    window = HudWindow(context)
    try:
        assert "不使用伪装实景" in window._banner.text()
        assert "simulated" in window._status.text()
        assert window._background.source_kind.value == "none"
        assert window._background._pixmap is None
        window.resize(1080, 620)
        window.show()
        qapp.processEvents()
        assert window.isVisible()
    finally:
        window.close()


def test_console_hud_toggle(qapp, context):
    console = ConsoleWindow(context)
    hud = HudWindow(context)
    console.attach_hud(hud)
    try:
        console._toggle_hud()
        assert hud.isVisible()
        console._toggle_hud()
        assert not hud.isVisible()
    finally:
        hud.close()
        console.close()


def test_refresh_devices_updates_table(qapp, context):
    window = ConsoleWindow(context)
    try:
        window._refresh_devices()
        assert window._table.rowCount() == 3
    finally:
        window.close()
