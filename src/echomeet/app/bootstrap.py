"""应用上下文组装（组合根）。

P0：加载配置 -> 初始化日志 -> 只读探测设备 -> 固定模拟模式。
P1 将在此引入 EventBus / SessionManager / DataSource；UI 只消费本上下文，
不直接调用设备读写。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

from echomeet import __version__
from echomeet.core.logging_setup import setup_logging
from echomeet.core.protocol import EVENT_SCHEMA_VERSION
from echomeet.core.settings import Settings
from echomeet.core.status import DeviceReport, SourceMode
from echomeet.devices.audio.probe import AudioProbe
from echomeet.devices.camera.probe import CameraProbe
from echomeet.devices.imu.probe import ImuProbe


@dataclass
class AppContext:
    """双窗口共享的应用上下文。P0 为静态快照；P1 起挂接事件总线。"""

    settings: Settings
    logger: logging.Logger
    source_mode: SourceMode
    device_reports: list[DeviceReport] = field(default_factory=list)

    @property
    def software_version(self) -> str:
        return __version__

    @property
    def event_schema_version(self) -> str:
        return EVENT_SCHEMA_VERSION

    def refresh_devices(self) -> list[DeviceReport]:
        """重新执行只读探测并更新快照。"""
        self.device_reports = _probe_all(self.settings)
        for report in self.device_reports:
            self.logger.info(
                "设备探测 [%s] %s -> %s：%s",
                report.kind,
                report.device_id,
                report.display_status,
                report.detail,
            )
        return self.device_reports


def _probe_all(settings: Settings) -> list[DeviceReport]:
    probes = (
        AudioProbe(settings.audio),
        ImuProbe(settings.imu),
        CameraProbe(settings.camera),
    )
    return [probe.probe() for probe in probes]


def build_context(
    config_path: Path | str | None = None,
    project_root: Path | str | None = None,
) -> AppContext:
    """构建应用上下文。无硬件/无配置时安全降级为模拟模式。"""
    settings = Settings.load(config_path=config_path, project_root=project_root)
    logger = setup_logging(settings)
    logger.info(
        "EchoMeet v%s 启动（事件协议 %s，P0 工程骨架）",
        __version__,
        EVENT_SCHEMA_VERSION,
    )
    # P0 未实现 live/replay 采集，固定 simulated；不存在静默切换 live 的路径。
    context = AppContext(settings=settings, logger=logger, source_mode=SourceMode.SIMULATED)
    context.refresh_devices()
    logger.info("数据源模式：%s（P0 无真实采集，全部设备状态见上方探测日志）", context.source_mode.value)
    return context