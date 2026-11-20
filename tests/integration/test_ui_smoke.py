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
        assert "模拟模式" in window._banner.text()
        assert "SIMULATED" in window._banner.text()
        assert window._table.rowCount() == 3
        statuses = [window._table.item(row, 1).text() for row in range(3)]
        assert all(s in {"NOT_CONNECTED", "NOT_VERIFIED", "DETECTED", "ERROR"} for s in statuses)
        assert "READY" not in statuses and "STREAMING" not in statuses
        assert "未开始" in window._session_label.text()
    finally:
        window.close()


def test_hud_shows_empty_state(qapp, context):
    window = HudWindow(context)
    try:
        assert "模拟模式" in window._banner.text()
        assert "simulated" in window._status.text()
        window.resize(960, 540)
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