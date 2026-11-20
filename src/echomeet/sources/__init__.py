"""统一数据源层（P1）。

- :class:`~echomeet.sources.base.DataSource`：live / replay / simulated 三模式抽象。
- :class:`~echomeet.sources.bus.EventBus`：跨窗口事件分发中心。
- :mod:`echomeet.sources.scenarios`：确定性测试夹具。
- 真实 live 采集在 P2/P3/P5 接入；在此之前任何路径都不得发布 live 事件。
"""

from echomeet.sources.base import DataSource
from echomeet.sources.buffers import BufferRegistry, StubBufferRegistry
from echomeet.sources.bus import EventBus
from echomeet.sources.live import LiveSource
from echomeet.sources.replay import ReplaySource, load_recording, write_recording
from echomeet.sources.simulated import SimulatedSource

__all__ = [
    "BufferRegistry",
    "DataSource",
    "EventBus",
    "LiveSource",
    "ReplaySource",
    "SimulatedSource",
    "StubBufferRegistry",
    "load_recording",
    "write_recording",
]
