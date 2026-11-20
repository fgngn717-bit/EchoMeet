"""设备状态与数据源模式的统一语义。

诚实性约束（需求 1.3 / F01）：
- 未接入设备必须显示 NOT_CONNECTED / NOT_VERIFIED，禁止显示"通过"。
- DETECTED 仅表示操作系统枚举到设备，不代表能力（如四路原始麦通道）已验证。
- P0 不产生 READY / STREAMING 状态；它们留给真实采集实现（P2/P3/P5）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Mapping


class SourceMode(str, Enum):
    """数据源模式。P0 固定为 SIMULATED；live/replay 在 P1 接入 DataSource。"""

    LIVE = "live"
    REPLAY = "replay"
    SIMULATED = "simulated"


class DeviceState(str, Enum):
    """设备生命周期状态（见架构文档 3.2）。

    NOT_VERIFIED 用于"本阶段未执行验证、无法断言存在与否"的设备（如 P0 的摄像头）。
    """

    NOT_FOUND = "NOT_FOUND"
    DETECTED = "DETECTED"
    CONFIGURING = "CONFIGURING"
    READY = "READY"
    STREAMING = "STREAMING"
    DISCONNECTED = "DISCONNECTED"
    ERROR = "ERROR"
    NOT_VERIFIED = "NOT_VERIFIED"


#: 面向用户展示时，这些状态统一显示为"未连接"。
_NOT_CONNECTED_STATES = frozenset({DeviceState.NOT_FOUND, DeviceState.DISCONNECTED})


@dataclass(frozen=True)
class DeviceReport:
    """一次设备探测的结果快照。

    capabilities 中的能力键（如 raw_channels_verified）未经实测必须为 False，
    不允许把枚举结果当作能力验证。
    """

    kind: str
    device_id: str
    state: DeviceState
    detail: str = ""
    capabilities: Mapping[str, object] = field(default_factory=dict)

    @property
    def display_status(self) -> str:
        """UI/诊断报告使用的状态文本。"""
        if self.state in _NOT_CONNECTED_STATES:
            return "NOT_CONNECTED"
        return self.state.value

    @property
    def is_usable(self) -> bool:
        """是否可用于真实采集。P0 所有设备均不可用。"""
        return self.state in (DeviceState.READY, DeviceState.STREAMING)