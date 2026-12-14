"""BufferRegistry：音频/视频大数据本体存取（P2 实装内存上界与淘汰）。

EventEnvelope 的 AudioPayload/CameraPayload 只携带 ``buffer_id`` 引用；
样本/像素本体由本接口管理，避免大数据进入 JSON 事件流。

合同约束：
- ``put`` 返回的 buffer_id 在同一进程内唯一且稳定；
- ``get`` 对已回收的 id 必须抛 :class:`KeyError`（不得返回空数据冒充）；
- 总内存有上界，超出时按 FIFO 淘汰并记录（背压观测属 P5）；
- 回放进程之间不共享 registry（回放数据走录制文件，不走内存注册表）。
"""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from typing import Any

import numpy as np


def _estimate_bytes(data: Any) -> int:
    """估算一份数据的字节占用。"""
    if isinstance(data, np.ndarray):
        return int(data.nbytes)
    if isinstance(data, (bytes, bytearray, memoryview)):
        return len(data)
    try:
        return int(data.nbytes)  # type: ignore[attr-defined]
    except AttributeError:
        return 64  # 未知类型按小对象估算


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


class BoundedBufferRegistry(BufferRegistry):
    """带内存上界与 FIFO 淘汰的进程内实现（P2 实装）。

    - ``max_bytes``：总内存上界；超出时按插入顺序淘汰最旧条目；
    - 淘汰计数在 :meth:`stats` 中可见，便于观察背压；
    - 线程安全（采集线程写、UI 线程读）。
    """

    def __init__(self, max_bytes: int = 64 * 1024 * 1024) -> None:
        if max_bytes < 1:
            raise ValueError(f"内存上界必须为正：{max_bytes}")
        self._max_bytes = max_bytes
        self._buffers: dict[str, Any] = {}
        self._sizes: dict[str, int] = {}
        self._order: list[str] = []
        self._next = 0
        self._memory_bytes = 0
        self._evicted = 0
        self._lock = threading.RLock()

    def put(self, data: Any) -> str:
        with self._lock:
            self._next += 1
            buffer_id = f"buf-{self._next:08d}"
            size = _estimate_bytes(data)
            self._buffers[buffer_id] = data
            self._sizes[buffer_id] = size
            self._order.append(buffer_id)
            self._memory_bytes += size
            self._evict_if_needed()
            return buffer_id

    def get(self, buffer_id: str) -> Any:
        with self._lock:
            return self._buffers[buffer_id]

    def release(self, buffer_id: str) -> None:
        with self._lock:
            size = self._sizes.pop(buffer_id, 0)
            self._memory_bytes -= size
            self._buffers.pop(buffer_id, None)
            if buffer_id in self._order:
                self._order.remove(buffer_id)

    def stats(self) -> dict[str, object]:
        with self._lock:
            return {
                "count": len(self._buffers),
                "evicted": self._evicted,
                "memory_bytes": self._memory_bytes,
                "max_bytes": self._max_bytes,
            }

    def _evict_if_needed(self) -> None:
        """淘汰最旧条目直到回到内存上界内。

        允许淘汰到只剩 0 条（否则单条超大数据会永久超限）；
        调用方通过 ``put`` 返回的 id 取不到数据时会得到 KeyError。
        """
        while self._memory_bytes > self._max_bytes and self._order:
            oldest = self._order.pop(0)
            size = self._sizes.pop(oldest, 0)
            self._buffers.pop(oldest, None)
            self._memory_bytes -= size
            self._evicted += 1
