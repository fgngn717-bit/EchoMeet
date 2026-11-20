"""应用上下文组装（组合根）。

P0：加载配置 -> 初始化日志 -> 只读探测设备 -> 固定模拟模式。
P1：挂接 SessionManager + EventBus；UI 与算法层只订阅总线，
不直接调用设备读写或数据源内部状态。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

from echomeet import __version__
from echomeet.core.logging_setup import setup_logging
from echomeet.core.protocol import EVENT_SCHEMA_VERSION
from echomeet.core.session import Session, SessionManager
from echomeet.core.settings import Settings
from echomeet.core.status import DeviceReport, SourceMode
from echomeet.devices.audio.probe import AudioProbe
from echomeet.devices.camera.probe import CameraProbe
from echomeet.devices.imu.probe import ImuProbe
from echomeet.sources.bus import EventBus


@dataclass
class AppContext:
    """双窗口共享的应用上下文。"""

    settings: Settings
    logger: logging.Logger
    source_mode: SourceMode
    sessions: SessionManager = field(default_factory=SessionManager)
    bus: EventBus | None = None
    device_reports: list[DeviceReport] = field(default_factory=list)

    @property
    def software_version(self) -> str:
        return __version__

    @property
    def event_schema_version(self) -> str:
        return EVENT_SCHEMA_VERSION

    # ---- 会话与总线 ----

    def attach_bus(self, bus: EventBus) -> None:
        """挂接事件总线（由 main 在 UI 创建前调用）。"""
        self.bus = bus

    def start_session(self, mode: SourceMode, note: str = "") -> Session:
        """开启新会话并重置总线序号记录。已有活动会话时显式报错。"""
        assert self.bus is not None  # main 启动流程保证先挂总线
        session = self.sessions.start_session(mode, note=note)
        self.bus.reset()
        self.logger.info("会话开始：%s（模式 %s）%s", session.session_id[:8], mode.value, note)
        return session

    def end_session(self) -> Session:
        """结束当前会话并重置总线序号记录。"""
        assert self.bus is not None
        ended = self.sessions.end_session()
        self.bus.reset()
        self.logger.info("会话结束：%s", ended.session_id[:8])
        return ended

    # ---- 设备探测 ----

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
        "EchoMeet v%s 启动（事件协议 %s，P1 统一事件与三模式框架）",
        __version__,
        EVENT_SCHEMA_VERSION,
    )
    # live 采集 P2/P3/P5 才接入；默认仅 simulated/replay 可用。
    context = AppContext(settings=settings, logger=logger, source_mode=SourceMode.SIMULATED)
    context.refresh_devices()
    context.attach_bus(EventBus(context.sessions))
    logger.info(
        "数据源模式：%s（真实采集未接入，硬件验收均为 PENDING_HARDWARE）",
        context.source_mode.value,
    )
    return context