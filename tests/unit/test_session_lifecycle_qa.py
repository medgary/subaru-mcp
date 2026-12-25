"""Extended lifecycle acceptance tests."""

from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest

from subaru_mcp.collector.lifecycle import SessionLifecycle, SessionLifecycleError
from subaru_mcp.collector.model import SessionConfig, SessionState
from subaru_mcp.registry.model import Protocol
from subaru_mcp.telemetry.clock import ManualClock

STAMP = datetime(2026, 1, 1, tzinfo=UTC)


class CountingClock:
    def __init__(self) -> None:
        self.value: Any = STAMP
        self.calls = 0

    def utc_now(self) -> datetime:
        self.calls += 1
        if isinstance(self.value, Exception):
            raise self.value
        return self.value

    def monotonic_ns(self) -> int:
        pytest.fail("Unexpected monotonic read")


def make_session(clock: Any) -> SessionLifecycle:
    return SessionLifecycle(SessionConfig("qa", Protocol.SSM), clock)


@pytest.mark.parametrize("early", [False, True])
def test_history_and_clock_counts(early: bool) -> None:
    clock = CountingClock()
    session = make_session(clock)
    history = [session.snapshot(), session.begin_start()]
    if not early:
        history.append(session.mark_running())
    history.append(session.begin_stop())
    assert clock.calls == 1
    clock.value = STAMP + timedelta(seconds=3)
    history.append(session.mark_stopped())
    assert clock.calls == 2
    assert history[0].started_at is None
    assert all(item.finished_at is None for item in history[:-1])
    assert history[-1].finished_at == clock.value
    assert len({id(item) for item in history}) == len(history)
    assert session.snapshot() is history[-1]


@pytest.mark.parametrize("terminal", [False, True])
def test_invalid_transition_precedes_reason_and_clock(terminal: bool) -> None:
    clock = CountingClock()
    session = make_session(clock)
    if terminal:
        session.begin_start()
        session.fail("original")
    before = session.snapshot()
    calls = clock.calls
    clock.value = RuntimeError("must not read")
    with pytest.raises(SessionLifecycleError):
        session.fail("")
    assert session.snapshot() is before
    assert clock.calls == calls


@pytest.mark.parametrize("phase", ["start", "stop", "fail"])
def test_clock_exception_identity_and_recovery(phase: str) -> None:
    clock = CountingClock()
    session = make_session(clock)
    if phase != "start":
        session.begin_start()
        session.begin_stop()
    before = session.snapshot()
    error = RuntimeError("clock unavailable")
    clock.value = error
    operation = {
        "start": session.begin_start,
        "stop": session.mark_stopped,
        "fail": lambda: session.fail("original"),
    }[phase]
    with pytest.raises(RuntimeError) as caught:
        operation()
    assert caught.value is error
    assert session.snapshot() is before
    clock.value = STAMP + timedelta(seconds=1)
    assert operation() is session.snapshot()


@pytest.mark.parametrize("method", ["utc_now", "monotonic_ns"])
def test_noncallable_clock_method(method: str) -> None:
    clock = CountingClock()
    setattr(clock, method, 123)
    with pytest.raises(ValueError):
        make_session(clock)
    assert clock.calls == 0


@pytest.mark.parametrize("phase", ["start", "stop", "fail"])
def test_nonzero_offset_rejected_atomically(phase: str) -> None:
    clock = CountingClock()
    session = make_session(clock)
    if phase != "start":
        session.begin_start()
        session.begin_stop()
    before = session.snapshot()
    clock.value = STAMP.astimezone(timezone(timedelta(hours=1)))
    with pytest.raises(ValueError):
        if phase == "start":
            session.begin_start()
        elif phase == "stop":
            session.mark_stopped()
        else:
            session.fail("failure")
    assert session.snapshot() is before


def test_manual_clock_shared_sessions() -> None:
    clock = ManualClock(utc_start=STAMP)
    first = make_session(clock)
    second = SessionLifecycle(SessionConfig("other", Protocol.OBD), clock)
    first.begin_start()
    clock.advance_ns(1_000_000_000)
    second.begin_start()
    first.mark_running()
    clock.advance_ns(2_000_000_000)
    first.fail(" failure ")
    assert first.snapshot().finished_at == STAMP + timedelta(seconds=3)
    assert first.snapshot().failure_reason == " failure "
    assert second.snapshot().started_at == STAMP + timedelta(seconds=1)
    assert second.snapshot().state is SessionState.STARTING
    assert second.snapshot().finished_at is None
