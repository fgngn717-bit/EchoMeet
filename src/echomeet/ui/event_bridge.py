"""EventBus -> Qt 主线程的安全转发桥（P1）。

总线回调可能来自工作线程；Signal(object) + AutoConnection 会自动以
QueuedConnection 投递到 QObject 所属（主）线程，UI 更新因此线程安全。
"""

from __future__ import annotations

from typing import Iterable

from PySide6.QtCore import QObject, Signal

from echomeet.core.events import EventEnvelope, EventType
from echomeet.sources.bus import EventBus


class QtEventBridge(QObject):
    """把 EventBus 事件转发为 Qt 信号。"""

    event_received = Signal(object)

    def __init__(
        self,
        bus: EventBus,
        event_types: Iterable[EventType] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._bus = bus
        self._event_types = tuple(event_types) if event_types is not None else None
        self._unsubscribe = None
        self.start()

    def start(self) -> None:
        if self._unsubscribe is None:
            self._unsubscribe = self._bus.subscribe(self._forward, self._event_types)

    def _forward(self, envelope: EventEnvelope) -> None:
        self.event_received.emit(envelope)

    def close(self) -> None:
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
