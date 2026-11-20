"""模拟数据源（P1）。

把 :mod:`echomeet.sources.scenarios` 的确定性夹具按虚拟时间表发布到总线。
事件全部标注 source_mode=simulated；UI 必须显示"模拟模式"。
"""

from __future__ import annotations

import threading

from echomeet.core.errors import SourceModeError
from echomeet.core.events import EventEnvelope
from echomeet.core.session import Session
from echomeet.core.status import SourceMode
from echomeet.core.timebase import now_monotonic_ns, now_utc
from echomeet.sources.base import DataSource
from echomeet.sources.bus import EventBus
from echomeet.sources.scenarios import Scenario


class SimulatedSource(DataSource):
    """按场景步骤发布模拟事件。

    - ``run_all``：一次性发布全部事件（测试与回放录制用）。
    - ``tick``：按真实时钟逐个发布（UI 演示用），间隔由步骤 offset_ns 决定。
    """

    mode = SourceMode.SIMULATED

    def __init__(self, scenario: Scenario, source_id: str = "sim:scenario") -> None:
        super().__init__(source_id)
        self._scenario = scenario
        self._pending: list[tuple[int, object]] = []  # (due_delta_ns, step)
        self._index = 0
        self._started_at_ns: int | None = None
        self._lock = threading.Lock()
        self._running = False

    @property
    def scenario_id(self) -> str:
        return self._scenario.scenario_id

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def has_pending(self) -> bool:
        """是否还有未发布的步骤（UI 判断播放是否结束）。"""
        with self._lock:
            return bool(self._pending)

    def start(self, bus: EventBus) -> None:
        if self._session is None:
            raise SourceModeError("SimulatedSource.start 前必须 bind(session)")
        with self._lock:
            self._pending = [(step.offset_ns, step) for step in self._scenario.steps]
            self._index = 0
            self._started_at_ns = now_monotonic_ns()
            self._running = True

    def stop(self) -> None:
        with self._lock:
            self._running = False
            self._pending.clear()

    def run_all(self, bus: EventBus) -> list[EventEnvelope]:
        """同步发布全部事件并返回已发布列表（会话模式必须为 simulated）。"""
        if self._session is None:
            raise SourceModeError("SimulatedSource.run_all 前必须 bind(session)")
        published: list[EventEnvelope] = []
        with self._lock:
            steps = list(self._scenario.steps)
            index0 = self._index
            self._index += len(steps)
        now = now_monotonic_ns()
        utc = now_utc()
        for offset, step in enumerate(steps):
            envelope = self._build_envelope(
                step, index0 + offset, now + offset, utc, self._session
            )
            bus.publish(envelope)
            published.append(envelope)
        return published

    def tick(self, bus: EventBus) -> int:
        """发布当前真实时钟已到期的步骤，返回本次发布数量。"""
        if not self._running or self._session is None:
            return 0
        now = now_monotonic_ns()
        utc = now_utc()
        published = 0
        while True:
            with self._lock:
                if not self._pending:
                    return published
                due_delta, step = self._pending[0]
                if self._started_at_ns is None or now < self._started_at_ns + due_delta:
                    return published
                self._pending.pop(0)
                index = self._index
                self._index += 1
                session = self._session
            envelope = self._build_envelope(step, index, now, utc, session)
            bus.publish(envelope)
            published += 1

    def _build_envelope(self, step, index: int, at_ns: int, utc, session: Session) -> EventEnvelope:
        from echomeet.sources.scenarios import scenario_event_id

        return EventEnvelope(
            event_id=scenario_event_id(self._scenario.scenario_id, index),
            session_id=session.session_id,
            sequence=self.next_sequence(),
            event_type=step.event_type,
            source_mode=self.mode,
            source_id=self._source_id,
            monotonic_ns=at_ns,
            utc=utc,
            coordinate_frame=step.coordinate_frame,
            calibration_id=step.calibration_id,
            confidence=step.confidence,
            expires_monotonic_ns=(at_ns + step.ttl_ns) if step.ttl_ns is not None else None,
            payload=step.payload,
        )
