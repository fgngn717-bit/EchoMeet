"""真实采集数据源抽象（P1 仅占位）。

真实 live 采集在 P2（XVF3800 音频）、P3（WT901C 串口）、P5（摄像头）分别
接入。在此之前任何 LiveSource 实例都不得发布事件，防止"伪造实测通过"。
"""

from __future__ import annotations

from abc import abstractmethod

from echomeet.core.errors import DeviceError
from echomeet.core.status import SourceMode
from echomeet.sources.base import DataSource
from echomeet.sources.bus import EventBus


class LiveSource(DataSource):
    """真实设备采集基类。open() 必须由子类在**实测验证**设备可用后实现。"""

    mode = SourceMode.LIVE

    def start(self, bus: EventBus) -> None:
        raise DeviceError(
            f"LiveSource({self.source_id}) 尚未接入真实设备："
            f"音频=P2 / IMU=P3 / 摄像头=P5。当前阶段禁止发布 live 事件。"
        )

    def stop(self) -> None:  # pragma: no cover - 占位实现
        return None

    @abstractmethod
    def open(self) -> None:
        """打开真实设备（P2/P3/P5 各自实现，失败必须显式报错）。"""
