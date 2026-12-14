"""应用上下文组装与诊断工具集成测试（无 Qt、无硬件）。"""

import pytest

from echomeet.app.bootstrap import build_context
from echomeet.core.status import DeviceState, SourceMode
from echomeet.tools.doctor import collect_report, main as doctor_main


def test_build_context_simulated_without_hardware(tmp_path):
    context = build_context(project_root=tmp_path)
    assert context.source_mode is SourceMode.SIMULATED
    assert len(context.device_reports) == 3
    assert {r.kind for r in context.device_reports} == {"audio", "imu", "camera"}
    # P5 起摄像头会被真实枚举：本机若有可读摄像头，READY 是**实测事实**而非谎报。
    # 但声学设备（音频/IMU）在本机未接入，必须仍不可用。
    by_kind = {r.kind: r for r in context.device_reports}
    assert not by_kind["audio"].is_usable
    assert not by_kind["imu"].is_usable
    # 摄像头状态必须与其能力声明自洽：READY ⟺ 真的读到过帧
    camera = by_kind["camera"]
    assert (camera.capabilities.get("preview_verified") is True) == (
        camera.state is DeviceState.READY
    )
    assert (tmp_path / "logs" / "echomeet.log").exists()


def test_refresh_devices_keeps_three_reports(tmp_path):
    context = build_context(project_root=tmp_path)
    reports = context.refresh_devices()
    assert len(reports) == 3
    assert context.device_reports is reports


def test_versions_exposed_separately(tmp_path):
    context = build_context(project_root=tmp_path)
    assert context.software_version != context.event_schema_version


def test_doctor_report_honest(tmp_path):
    from echomeet.core.settings import Settings

    report = collect_report(Settings.load(project_root=tmp_path))
    assert "PENDING_HARDWARE" in report
    assert "Python" in report
    assert "NOT_CONNECTED" in report or "NOT_VERIFIED" in report or "ERROR" in report


def test_doctor_cli_writes_report(tmp_path, capsys):
    out = tmp_path / "env.md"
    code = doctor_main(["--output", str(out)])
    assert code == 0
    assert out.exists()
    assert "环境诊断" in out.read_text(encoding="utf-8")


def test_main_help_exits_zero():
    from echomeet.app.main import main

    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0