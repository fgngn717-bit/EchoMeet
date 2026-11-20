"""设备适配器统一接口。

后续阶段（P2/P3/P5）的采集适配器须实现同一 probe 合同，
并在此基础上扩展 open/start/stop；P0 不定义采集接口以免提前实装。
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from echomeet.core.status import DeviceReport


@runtime_checkable
class DeviceProbe(Protocol):
    """只读设备探测接口。"""

    kind: str

    def probe(self) -> DeviceReport:
        """返回当前真实探测结果。不得伪造 READY/能力验证。"""
        ...