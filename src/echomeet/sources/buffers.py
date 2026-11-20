"""BufferRegistry：音频/视频大数据本体存取合同（P1 预留，P2/P5 实装）。

EventEnvelope 的 AudioPayload/CameraPayload 只携带 ``buffer_id`` 引用；
样本/像素本体由本接口管理，避免大数据进入 JSON 事件流。

合同约束：
- ``put`` 返回的 buffer_id 在同一进程内唯一且稳定；
- ``get`` 对已回收的 id 必须抛 :class:`KeyError`（不得返回空数据冒充）；
- 总内存有上界，超出时按 FIFO 淘汰并记录（背压观测属 P5）；
- 回放进程之间不共享 registry（回放数据走录制文件，不走内存注册表）。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class BufferRegistry(ABC):
    """大数据缓冲注册表接口。"""

    @abstractmethod
    def put(self, data: Any) -> str:
        """登记一份数据，返回唯一 buffer_id。"""

    @abstractmethod
    def get(self, buffer_id: str) -> Any:
        """按 id 取回数据；不存在时抛 KeyError。"""

    @abstractmethod
    def release(self, buffer_id: str) -> None:
        """显式释放（缺省也允许 GC/FIFO 淘汰）。"""

    @abstractmethod
    def stats(self) -> dict[str, object]:
        """当前条目数、估算内存占用与淘汰计数（背压/诊断用）。"""


class StubBufferRegistry(BufferRegistry):
    """最简进程内实现（dict，无淘汰）。

    仅供测试/模拟路径使用；带内存上界与淘汰的实现属 P2/P5。
    """

    def __init__(self) -> None:
        self._buffers: dict[str, Any] = {}
        self._next = 0

    def put(self, data: Any) -> str:
        self._next += 1
        buffer_id = f"buf-{self._next:08d}"
        self._buffers[buffer_id] = data
        return buffer_id

    def get(self, buffer_id: str) -> Any:
        return self._buffers[buffer_id]

    def release(self, buffer_id: str) -> None:
        self._buffers.pop(buffer_id, None)

    def stats(self) -> dict[str, object]:
        return {"count": len(self._buffers), "evicted": 0, "memory_bytes": None}
