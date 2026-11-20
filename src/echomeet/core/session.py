"""实验会话生命周期（P1）。

- Session 以 ``session_id`` 为中心；跨窗口、跨模块的事件都携带同一 id。
- 会话一经结束（ENDED）不得再发布事件；同一时刻只允许一个活动会话。
- 会话模式（live/replay/simulated）在创建时固定，事件来源模式与会话
  模式不一致时由 EventBus 拒绝，禁止静默覆写。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum

from echomeet.core.errors import SessionError
from echomeet.core.status import SourceMode


class SessionState(str, Enum):
    ACTIVE = "active"
    ENDED = "ended"


@dataclass(frozen=True)
class Session:
    """一次数据采集/回放/模拟会话。"""

    session_id: str
    mode: SourceMode
    created_utc: datetime
    state: SessionState = SessionState.ACTIVE
    note: str = ""

    def end(self) -> "Session":
        """结束会话，返回 ENDED 状态的新快照（Session 不可变）。"""
        if self.state is SessionState.ENDED:
            raise SessionError(f"会话 {self.session_id} 已结束，不能重复结束")
        return Session(
            session_id=self.session_id,
            mode=self.mode,
            created_utc=self.created_utc,
            state=SessionState.ENDED,
            note=self.note,
        )

    @property
    def is_active(self) -> bool:
        return self.state is SessionState.ACTIVE


class SessionManager:
    """管理当前唯一活动会话的生命周期。"""

    def __init__(self) -> None:
        self._active: Session | None = None
        self._ended: list[Session] = []

    @property
    def active(self) -> Session | None:
        return self._active

    def start_session(self, mode: SourceMode, note: str = "") -> Session:
        """创建新会话。已有活动会话时必须先显式结束，避免数据混淆。"""
        if self._active is not None:
            raise SessionError(
                f"会话 {self._active.session_id} 仍在进行，"
                f"请先 end_session() 再开启新模式（禁止静默切换）"
            )
        session = Session(
            session_id=str(uuid.uuid4()),
            mode=mode,
            created_utc=datetime.now(timezone.utc),
            note=note,
        )
        self._active = session
        return session

    def end_session(self) -> Session:
        """结束当前活动会话。"""
        if self._active is None:
            raise SessionError("当前没有活动会话")
        ended = self._active.end()
        self._ended.append(ended)
        self._active = None
        return ended

    @property
    def ended_sessions(self) -> tuple[Session, ...]:
        return tuple(self._ended)
