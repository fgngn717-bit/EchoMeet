"""EchoMeet 双窗口启动入口。

用法：
    python -m echomeet.app.main [--config 路径]

P0：科研控制台 + 独立眼镜模拟器，均为"待接入设备/数据"外壳。
Qt 依赖延迟导入，保证核心模块测试无需 PySide6。
"""

from __future__ import annotations

import argparse
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="echomeet",
        description="声遇 EchoMeet 科研控制台与眼镜模拟器（P0 工程骨架，无硬件时以模拟模式启动）",
    )
    parser.add_argument("--config", default=None, help="TOML 配置文件路径（默认 configs/default.toml）")
    args = parser.parse_args(argv)

    from echomeet.app.bootstrap import build_context

    try:
        context = build_context(config_path=args.config)
    except Exception as exc:
        print(f"[错误] 初始化失败：{exc}", file=sys.stderr)
        print("请运行 doctor.bat 检查环境，或核对 --config 指定的配置文件。", file=sys.stderr)
        return 2

    try:
        from PySide6.QtWidgets import QApplication
    except ImportError as exc:
        context.logger.error("PySide6 不可用：%s", exc)
        print("[错误] 未安装 PySide6，请先运行 install.bat。", file=sys.stderr)
        return 2

    from echomeet.ui.console.main_window import ConsoleWindow
    from echomeet.ui.hud.hud_window import HudWindow
    from echomeet.ui.theme import apply_theme

    app = QApplication(sys.argv[:1])
    app.setApplicationName("EchoMeet")
    app.setApplicationVersion(context.software_version)
    apply_theme(app)

    console = ConsoleWindow(context)
    hud = HudWindow(context)
    console.attach_hud(hud)
    console.show()
    hud.show()
    context.logger.info("双窗口已启动：科研控制台 + 眼镜模拟器（模拟模式）")
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())