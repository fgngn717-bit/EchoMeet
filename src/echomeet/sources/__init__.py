"""统一数据源层（P1 建骨架；P2/P3 接入真实采集）。

- :class:`~echomeet.sources.base.DataSource`：live / replay / simulated 三模式抽象。
- :class:`~echomeet.sources.bus.EventBus`：跨窗口事件分发中心。
- :mod:`echomeet.sources.scenarios`：确定性测试夹具。
- :mod:`echomeet.sources.audio_live` / :mod:`echomeet.sources.imu_live`：
  P2/P3 的真实采集源（采集在工作线程，UI 只渲染）。

诚实性：live 源只有在对应硬件实测接入后才能发布 live 事件；
采集通道数不足时会显式报错，不会用复制通道冒充多麦。
"""

from echomeet.sources.audio_live import AudioLiveSource, AudioSourceStats
from echomeet.sources.base import DataSource
from echomeet.sources.buffers import (
    BoundedBufferRegistry,
    BufferRegistry,
    StubBufferRegistry,
)
from echomeet.sources.bus import EventBus
from echomeet.sources.doa_source import (
    DOA_TTL_NS,
    CompensationPair,
    DoaEstimatorSource,
    DoaSourceStats,
)
from echomeet.sources.imu_live import ImuLiveSource, SourceStats
from echomeet.sources.live import LiveSource
from echomeet.sources.replay import ReplaySource, load_recording, write_recording
from echomeet.sources.simulated import SimulatedSource

__all__ = [
    "DOA_TTL_NS",
    "AudioLiveSource",
    "AudioSourceStats",
    "BoundedBufferRegistry",
    "BufferRegistry",
    "CompensationPair",
    "DataSource",
    "DoaEstimatorSource",
    "DoaSourceStats",
    "EventBus",
    "ImuLiveSource",
    "LiveSource",
    "ReplaySource",
    "SimulatedSource",
    "SourceStats",
    "StubBufferRegistry",
    "load_recording",
    "write_recording",
]
