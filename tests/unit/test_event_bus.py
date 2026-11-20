"""会话生命周期与事件总线测试（P1）。"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest

from echomeet.core.errors import ExpiredEventError, SessionError, SourceModeError
from echomeet.core.events import CoordinateFrame, EventEnvelope, EventType, ImuPayload
from echomeet.core.session import Session, SessionManager, SessionState
from echomeet.core.status import SourceMode
from tests.helpers import make_bus, make_doa_envelope


class TestSession:
    def test_start_and_end(self):
        mgr = SessionManager()
        session = mgr.start_session(SourceMode.SIMULATED)
        assert session.state is SessionState.ACTIVE
        assert mgr.active is session
        ended = mgr.end_session()
        assert ended.state is SessionState.ENDED
        assert ended.session_id == session.session_id
        assert mgr.active is None

    def test_cannot_end_twice(self):
        session = Session(
            session_id="s",
            mode=SourceMode.SIMULATED,
            created_utc=datetime(2026, 1, 1, tzinfo=timezone.utc),
        ).end()
        with pytest.raises(SessionError):
            session.end()

    def test_cannot_switch_mode_without_ending(self):
        mgr = SessionManager()
        mgr.start_session(SourceMode.SIMULATED)
        with pytest.raises(SessionError):
            mgr.start_session(SourceMode.REPLAY)


class TestEventBus:
    def test_publish_to_all_subscribers(self):
        bus, sessions = make_bus(mode=SourceMode.SIMULATED)
        received: list[str] = []
        bus.subscribe(lambda e: received.append(e.event_id))
        bus.publish(make_doa_envelope(sessions.active, sequence=0))
        assert received == ["evt-0"]

    def test_expired_event_rejected(self):
        bus, sessions = make_bus(mode=SourceMode.SIMULATED, clock=lambda: 10_000_000_000)
        env = make_doa_envelope(
            sessions.active, sequence=0, monotonic_ns=1_000_000_000, expires_monotonic_ns=2_000_000_000
        )
        with pytest.raises(ExpiredEventError):
            bus.publish(env)

    def test_mode_mismatch_not_silently_overwritten(self):
        bus, sessions = make_bus(mode=SourceMode.SIMULATED)
        env = make_doa_envelope(sessions.active, sequence=0, source_mode=SourceMode.LIVE)
        with pytest.raises(SourceModeError):
            bus.publish(env)

    def test_no_session_rejects(self):
        bus, sessions = make_bus(mode=SourceMode.SIMULATED)
        sessions.end_session()
        with pytest.raises(SessionError):
            bus.publish(make_doa_envelope(str(uuid.uuid4()), sequence=0))

    def test_wrong_session_rejects(self):
        bus, sessions = make_bus(mode=SourceMode.SIMULATED)
        with pytest.raises(SessionError):
            bus.publish(make_doa_envelope("other-session", sequence=0))

    def test_sequence_must_increase(self):
        bus, sessions = make_bus(mode=SourceMode.SIMULATED)
        bus.publish(make_doa_envelope(sessions.active, sequence=0))
        with pytest.raises(SourceModeError):
            bus.publish(make_doa_envelope(sessions.active, sequence=0))
        bus.publish(make_doa_envelope(sessions.active, sequence=1))

    def test_event_type_filtering(self):
        bus, sessions = make_bus(mode=SourceMode.SIMULATED)
        doa_seen: list[str] = []
        all_seen: list[str] = []
        bus.subscribe(lambda e: doa_seen.append(e.event_id), [EventType.DOA_ESTIMATE])
        bus.subscribe(lambda e: all_seen.append(e.event_id))
        bus.publish(make_doa_envelope(sessions.active, sequence=0))
        bus.publish(
            EventEnvelope(
                event_id="evt-imu",
                session_id=sessions.active.session_id,
                sequence=1,
                event_type=EventType.IMU_POSE,
                source_mode=SourceMode.SIMULATED,
                source_id="sim:test",
                monotonic_ns=1_000_000_000,
                payload=ImuPayload(roll_deg=0, pitch_deg=0, yaw_deg=5),
                coordinate_frame=CoordinateFrame.HEAD,
            )
        )
        assert doa_seen == ["evt-0"]
        assert len(all_seen) == 2

    def test_subscriber_exception_does_not_block_others(self):
        bus, sessions = make_bus(mode=SourceMode.SIMULATED)
        seen: list[str] = []

        def broken(_):
            raise RuntimeError("boom")

        bus.subscribe(broken)
        bus.subscribe(lambda e: seen.append(e.event_id))
        delivered = bus.publish(make_doa_envelope(sessions.active, sequence=0))
        assert seen == ["evt-0"]
        assert delivered == 1

    def test_unsubscribe(self):
        bus, sessions = make_bus(mode=SourceMode.SIMULATED)
        seen: list[str] = []
        unsub = bus.subscribe(lambda e: seen.append(e.event_id))
        unsub()
        bus.publish(make_doa_envelope(sessions.active, sequence=0))
        assert seen == []

    def test_reset_allows_new_session_sequence(self):
        bus, sessions = make_bus(mode=SourceMode.SIMULATED)
        bus.publish(make_doa_envelope(sessions.active, sequence=5))
        sessions.end_session()
        bus.reset()
        session2 = sessions.start_session(SourceMode.SIMULATED)
        bus.publish(make_doa_envelope(session2, sequence=0))  # 新会话序号重新从 0 开始
