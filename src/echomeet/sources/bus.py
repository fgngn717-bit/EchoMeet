"""统一事件总线（P1）。

- 线程安全；采集线程与 Qt UI 线程都通过本总线分发事件
  （Qt 侧经 ``ui.event_bridge`` 转发到主线程）。
- 发布时强制校验：
  1. 事件所属会话必须是当前活动会话（跨会话事件直接拒绝）；
  2. 事件来源模式必须等于会话模式（防止 live/replay/simulated 混流）；
  3. 事件必须未过期（``expires_monotonic_ns`` <= 当前单调时钟 → 拒绝）；
  4. 同一 source 的 sequence 必须严格递增（乱序/回绕拒绝）。
- 订阅回调中的异常被记录并吞掉，不阻断其他订阅者。
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterable
from typing import Any

from echomeet.core.errors import ExpiredEventError, SessionError, SourceModeError
from echomeet.core.events import EventEnvelope, EventType
from echomeet.core.session import SessionManager
from echomeet.core.timebase import now_monotonic_ns

logger = logging.getLogger(__name__)

Subscriber = Callable[[EventEnvelope], Any]


class EventBus:
    """跨窗口、跨模块的事件分发中心。"""

    def __init__(
        self,
        sessions: SessionManager,
        clock: Callable[[], int] = now_monotonic_ns,
    ) -> None:
        self._sessions = sessions
        self._clock = clock
        self._lock = threading.RLock()
        self._subscribers: list[tuple[Subscriber, frozenset[EventType] | None]] = []
        self._last_sequence: dict[str, int] = {}

    # ---- 订阅 ----

    def subscribe(
        self,
        callback: Subscriber,
        event_types: Iterable[EventType] | None = None,
    ) -> Callable[[], None]:
        """订阅事件。event_types 为 None 表示订阅全部类型。

        返回取消订阅函数。
        """
        types = frozenset(event_types) if event_types is not None else None
        with self._lock:
            self._subscribers.append((callback, types))

        def _unsubscribe() -> None:
            with self._lock:
                self._subscribers = [
                    (cb, t) for cb, t in self._subscribers if cb is not callback
                ]

        return _unsubscribe

    # ---- 发布 ----

    def publish(self, envelope: EventEnvelope) -> int:
        """发布一个事件，返回成功分发的订阅者数量。

        会话/模式/过期/序号校验失败抛出对应异常，事件不会被分发。
        """
        self._validate(envelope)
        with self._lock:
            subscribers = [
                (cb, types)
                for cb, types in self._subscribers
                if types is None or envelope.event_type in types
            ]
        delivered = 0
        for callback, _ in subscribers:
            try:
                callback(envelope)
                delivered += 1
            except Exception:  # noqa: BLE001 —— 单个订阅者故障不阻断其他窗口
                logger.exception("事件订阅者处理失败：%s", callback)
        return delivered

    def _validate(self, envelope: EventEnvelope) -> None:
        active = self._sessions.active
        if active is None:
            raise SessionError("当前没有活动会话，拒绝发布事件")
        if envelope.session_id != active.session_id:
            raise SessionError(
                f"事件 session_id={envelope.session_id} 与当前活动会话 "
                f"{active.session_id} 不一致"
            )
        if envelope.source_mode is not active.mode:
            raise SourceModeError(
                f"事件来源模式 {envelope.source_mode.value} 与会话模式 "
                f"{active.mode.value} 不一致，拒绝发布（禁止静默覆写）"
            )
        now = self._clock()
        if envelope.expires_monotonic_ns is not None and envelope.expires_monotonic_ns <= now:
            raise ExpiredEventError(
                f"事件 {envelope.event_id} 已过期：expires={envelope.expires_monotonic_ns}, "
                f"now={now}"
            )
        with self._lock:
            last = self._last_sequence.get(envelope.source_id)
            if last is not None and envelope.sequence <= last:
                raise SourceModeError(
                    f"源 {envelope.source_id} 的 sequence 必须严格递增："
                    f"{envelope.sequence} <= {last}"
                )
            self._last_sequence[envelope.source_id] = envelope.sequence

    # ---- 生命周期 ----

    def reset(self) -> None:
        """会话切换/结束时清空 sequence 记录（订阅关系保留）。"""
        with self._lock:
            self._last_sequence.clear()
