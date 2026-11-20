"""测试辅助工厂：总线、会话与事件的快速构造。"""

from __future__ import annotations

from typing import Callable

from echomeet.core.events import CoordinateFrame, DoaPayload, EventEnvelope, EventType
from echomeet.core.session import SessionManager
from echomeet.core.status import SourceMode
from echomeet.sources.bus import EventBus


def make_bus(
    mode: SourceMode = SourceMode.SIMULATED,
    clock: Callable[[], int] | None = None,
) -> tuple[EventBus, SessionManager]:
    """构造带活动会话的总线。clock 缺省返回固定小值（事件都不会过期）。"""
    sessions = SessionManager()
    sessions.start_session(mode)
    if clock is None:
        current = [1_000_000_000]
        clock = lambda: current[0]  # noqa: E731
    return EventBus(sessions, clock=clock), sessions


def make_doa_envelope(
    session,
    sequence: int = 0,
    source_mode: SourceMode = SourceMode.SIMULATED,
    source_id: str = "sim:test",
    monotonic_ns: int = 1_000_000_000,
    expires_monotonic_ns: int | None = None,
    azimuth_deg: float = 30.0,
) -> EventEnvelope:
    """构造一个合法 DOA 事件（session 可传 Session 或 session_id 字符串）。"""
    session_id = session.session_id if hasattr(session, "session_id") else str(session)
    return EventEnvelope(
        event_id=f"evt-{sequence}",
        session_id=session_id,
        sequence=sequence,
        event_type=EventType.DOA_ESTIMATE,
        source_mode=source_mode,
        source_id=source_id,
        monotonic_ns=monotonic_ns,
        payload=DoaPayload(azimuth_deg=azimuth_deg, valid=True, algorithm="test/1"),
        coordinate_frame=CoordinateFrame.ARRAY,
        expires_monotonic_ns=expires_monotonic_ns,
    )
