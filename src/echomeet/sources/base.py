"""DataSource 统一抽象（P1）。

所有数据源（live/replay/simulated）都通过 EventBus 发布统一 EventEnvelope；
UI 与算法层只订阅总线，不直接触碰设备或文件。
"""

from __future__ import annotations

import itertools
from abc import ABC, abstractmethod
from typing import ClassVar

from echomeet.core.session import Session
from echomeet.sources.bus import EventBus


class DataSource(ABC):
    """数据源基类。子类声明自己的模式并实现 start/stop。"""

    mode: ClassVar  # SourceMode，子类必须覆盖

    def __init__(self, source_id: str) -> None:
        if not source_id:
            raise ValueError("source_id 不能为空")
        self._source_id = source_id
        self._sequence = itertools.count()
        self._session: Session | None = None

    @property
    def source_id(self) -> str:
        return self._source_id

    @property
    def session(self) -> Session | None:
        return self._session

    def bind(self, session: Session) -> None:
        """绑定会话并重置序号（每个会话内 sequence 从 0 严格递增）。"""
        self._session = session
        self._sequence = itertools.count()

    def next_sequence(self) -> int:
        return next(self._sequence)

    @abstractmethod
    def start(self, bus: EventBus) -> None:
        """开始向总线发布事件。必须先 bind(session)。"""

    @abstractmethod
    def stop(self) -> None:
        """停止发布并释放资源。"""
