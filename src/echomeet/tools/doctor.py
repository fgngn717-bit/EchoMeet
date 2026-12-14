"""环境诊断 CLI（doctor）。

用法：
    python -m echomeet.tools.doctor [--config 路径] [--output 报告.md]

输出真实环境信息：Python、依赖版本、音频输入端点、COM 口、摄像头状态、
磁盘空间、Git。缺失硬件如实显示 NOT_CONNECTED / NOT_VERIFIED，
诊断本身不因缺硬件而失败（退出码 0），但绝不输出"通过"。
"""

from __future__ import annotations

import argparse
import importlib
import platform
import shutil
import subprocess
import sys
from pathlib import Path

from echomeet import __version__
from echomeet.core.protocol import EVENT_SCHEMA_VERSION
from echomeet.core.settings import Settings

_DEPENDENCIES = (
    ("PySide6", "PySide6"),
    ("numpy", "numpy"),
    ("scipy", "scipy"),
    ("opencv-python", "cv2"),
    ("pyserial", "serial"),
    ("sounddevice", "sounddevice"),
    ("pytest", "pytest"),
)


def _dependency_lines() -> list[str]:
    lines = []
    for dist_name, module_name in _DEPENDENCIES:
        try:
            module = importlib.import_module(module_name)
            version = getattr(module, "__version__", None)
            if version is None and module_name == "PySide6":
                import PySide6

                version = PySide6.__version__
            lines.append(f"  - {dist_name}: 已安装（{version or '版本未知'}）")
        except Exception as exc:
            lines.append(f"  - {dist_name}: 缺失/不可用（{exc}）")
    return lines


def _device_lines(settings: Settings) -> list[str]:
    from echomeet.devices.audio.probe import AudioProbe
    from echomeet.devices.camera.probe import CameraProbe
    from echomeet.devices.imu.probe import ImuProbe

    lines = []
    for probe in (AudioProbe(settings.audio), ImuProbe(settings.imu), CameraProbe(settings.camera)):
        report = probe.probe()
        lines.append(f"  - [{report.kind}] {report.device_id}: {report.display_status}")
        if report.detail:
            lines.append(f"    {report.detail}")
    return lines


def _git_line() -> str:
    try:
        result = subprocess.run(
            ["git", "--version"], capture_output=True, text=True, timeout=10
        )
        if result.returncode == 0:
            return f"  - Git: {result.stdout.strip()}"
    except Exception:
        pass
    return "  - Git: 不可用（未安装或不在 PATH）"


def collect_report(settings: Settings | None = None) -> str:
    """收集真实环境诊断文本（Markdown）。"""
    settings = settings or Settings.load()
    lines: list[str] = []
    lines.append(f"# EchoMeet 环境诊断（软件 v{__version__} / 事件协议 {EVENT_SCHEMA_VERSION}）")
    lines.append("")
    lines.append("## Python")
    lines.append(f"  - 版本: {platform.python_version()}（要求 3.12.x）")
    lines.append(f"  - 解释器: {sys.executable}")
    ok = sys.version_info[:2] == (3, 12)
    lines.append(f"  - 版本符合: {'是' if ok else '否（请更换 Python 3.12 环境）'}")
    lines.append(f"  - 系统: {platform.system()} {platform.release()} ({platform.machine()})")
    lines.append("")
    lines.append("## 依赖")
    lines.extend(_dependency_lines())
    lines.append("")
    lines.append("## 设备（只读探测；未验证不等于通过）")
    lines.extend(_device_lines(settings))
    lines.append("")
    lines.append("## 磁盘与工具")
    try:
        usage = shutil.disk_usage(settings.project_root)
        lines.append(
            f"  - 工程目录 {settings.project_root} 所在磁盘剩余: "
            f"{usage.free / (1024 ** 3):.1f} GiB / 共 {usage.total / (1024 ** 3):.1f} GiB"
        )
    except Exception as exc:
        lines.append(f"  - 磁盘空间检查失败: {exc}")
    lines.append(_git_line())
    lines.append("")
    lines.append("## 硬件关卡状态")
    lines.append("")
    lines.append(
        "  - **G1（XVF3800 四路原始麦）**：PENDING_HARDWARE —— "
        "端点枚举与多通道录制工具已实现（probe_audio / record_multichannel），"
        "但**未接入设备**，四路独立原始信号与通道顺序尚未实测确认。"
    )
    lines.append(
        "  - **G2（WT901C-TTL 姿态流）**：PENDING_HARDWARE —— "
        "WIT 协议解析器与串口实现已完成并通过合成字节流测试，"
        "但**未接入设备**，轴向/正方向/归零与漂移尚未实测核对。"
    )
    lines.append(
        "  - **G3（GCC-PHAT 方向估计）**：合成部分 ✅ 完成（平均误差 0.32°），"
        "**实机部分 PENDING_HARDWARE** —— 依赖 G1；无固定方位声源真值，"
        "真实精度尚不可知。"
    )
    lines.append(
        "  - **G4（摄像头实景）**：软件部分 ✅ 完成 —— "
        "摄像头枚举/打开/取帧已实现（probe_camera 可出证据截图），"
        "HUD 实景背景可用；摄像头不可用时保持空状态，不伪装实景。"
        "详见 docs/P5_验收记录.md。"
    )
    lines.append("")
    lines.append(
        "> 本诊断只反映真实环境信息，不构成任何硬件能力验证；"
        "工具链就绪 ≠ 硬件已通过。"
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="echomeet-doctor", description="EchoMeet 环境诊断")
    parser.add_argument("--config", default=None, help="TOML 配置文件路径")
    parser.add_argument("--output", default=None, help="将诊断报告写入指定 Markdown 文件")
    args = parser.parse_args(argv)

    try:
        settings = Settings.load(config_path=args.config)
    except Exception as exc:
        print(f"[错误] 配置加载失败：{exc}", file=sys.stderr)
        return 2

    report = collect_report(settings)
    print(report)

    if args.output:
        out = Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(report + "\n", encoding="utf-8")
        print(f"\n[提示] 报告已写入：{out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())