"""Acceptance tests for the synchronous session lifecycle."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from subaru_mcp.collector.lifecycle import SessionLifecycle, SessionLifecycleError
from subaru_mcp.collector.model import SessionConfig, SessionSnapshot, SessionState
from subaru_mcp.registry.model import Protocol
from subaru_mcp.telemetry.clock import ManualClock

STAMP = datetime(2026, 1, 1, tzinfo=UTC)
OPERATIONS = ("begin_start", "mark_running", "begin_stop", "mark_stopped", "fail")
PATHS = {
    SessionState.CREATED: (),
    SessionState.STARTING: ("begin_start",),
    SessionState.RUNNING: ("begin_start", "mark_running"),
    SessionState.STOPPING: ("begin_start", "mark_running", "begin_stop"),
    SessionState.STOPPED: ("begin_start", "mark_running", "begin_stop", "mark_stopped"),
    SessionState.FAILED: ("begin_start", "fail"),
}
ALLOWED = {
    (SessionState.CREATED, "begin_start"): SessionState.STARTING,
    (SessionState.STARTING, "mark_running"): SessionState.RUNNING,
    (SessionState.STARTING, "begin_stop"): SessionState.STOPPING,
    (SessionState.RUNNING, "begin_stop"): SessionState.STOPPING,
    (SessionState.STOPPING, "mark_stopped"): SessionState.STOPPED,
    (SessionState.STARTING, "fail"): SessionState.FAILED,
    (SessionState.RUNNING, "fail"): SessionState.FAILED,
    (SessionState.STOPPING, "fail"): SessionState.FAILED,
}


class SpyClock:
    def __init__(self) -> None:
        self.value: Any = STAMP
        self.calls = 0

    def utc_now(self) -> datetime:
        self.calls += 1
        if isinstance(self.value, Exception):
            raise self.value
        return self.value

    def monotonic_ns(self) -> int:
        pytest.fail("Lifecycle must not read monotonic clock")


def invoke(lifecycle: SessionLifecycle, operation: str) -> SessionSnapshot:
    method = getattr(lifecycle, operation)
    return method(" failure ") if operation == "fail" else method()


def reach(lifecycle: SessionLifecycle, state: SessionState) -> None:
    for operation in PATHS[state]:
        invoke(lifecycle, operation)


@pytest.mark.parametrize("protocol", list(Protocol))
def test_initial(protocol: Protocol) -> None:
    clock = SpyClock()
    lifecycle = SessionLifecycle(SessionConfig(" session ", protocol), clock)
    assert lifecycle.snapshot() == SessionSnapshot(
        " session ", protocol, SessionState.CREATED
    )
    assert clock.calls == 0


@pytest.mark.parametrize("state", list(SessionState))
@pytest.mark.parametrize("operation", OPERATIONS)
def test_transition_matrix(state: SessionState, operation: str) -> None:
    clock = SpyClock()
    lifecycle = SessionLifecycle(SessionConfig("s", Protocol.SSM), clock)
    reach(lifecycle, state)
    before = lifecycle.snapshot()
    calls = clock.calls
    target = ALLOWED.get((state, operation))
    if target is None:
        with pytest.raises(SessionLifecycleError):
            invoke(lifecycle, operation)
        assert lifecycle.snapshot() is before
        assert clock.calls == calls
    else:
        after = invoke(lifecycle, operation)
        assert after is lifecycle.snapshot()
        assert after is not before
        assert after.state is target
        assert before.state is state
        assert after.session_id == before.session_id
        assert after.protocol is before.protocol
        assert after.started_at == STAMP
        terminal = target in (SessionState.STOPPED, SessionState.FAILED)
        assert after.finished_at == (STAMP if terminal else None)
        assert after.failure_reason == (
            " failure " if target is SessionState.FAILED else None
        )
        assert clock.calls == calls + int(
            operation in ("begin_start", "mark_stopped", "fail")
        )


@pytest.mark.parametrize("reason", [None, 1, True, "", "  "])
def test_invalid_reason(reason: Any) -> None:
    clock = SpyClock()
    lifecycle = SessionLifecycle(SessionConfig("s", Protocol.OBD), clock)
    before = lifecycle.begin_start()
    with pytest.raises(ValueError):
        lifecycle.fail(reason)
    assert lifecycle.snapshot() is before
    assert clock.calls == 1


@pytest.mark.parametrize(
    "operation,state",
    [
        ("begin_start", SessionState.CREATED),
        ("mark_stopped", SessionState.STOPPING),
        ("fail", SessionState.RUNNING),
    ],
)
@pytest.mark.parametrize(
    "bad", [None, STAMP.replace(tzinfo=None), RuntimeError("clock failed")]
)
def test_clock_failure(operation: str, state: SessionState, bad: Any) -> None:
    clock = SpyClock()
    lifecycle = SessionLifecycle(SessionConfig("s", Protocol.SSM), clock)
    reach(lifecycle, state)
    before = lifecycle.snapshot()
    clock.value = bad
    with pytest.raises(RuntimeError if isinstance(bad, RuntimeError) else ValueError):
        invoke(lifecycle, operation)
    assert lifecycle.snapshot() is before
    clock.value = STAMP
    assert invoke(lifecycle, operation) is lifecycle.snapshot()


def test_backward_utc_and_independence() -> None:
    clock = ManualClock(utc_start=STAMP)
    first = SessionLifecycle(SessionConfig("a", Protocol.SSM), clock)
    second = SessionLifecycle(SessionConfig("b", Protocol.OBD), clock)
    started = first.begin_start()
    first.mark_running()
    first.begin_stop()
    clock.set_utc(STAMP - timedelta(days=1))
    finished = first.mark_stopped()
    assert finished.started_at == STAMP
    assert finished.finished_at == STAMP - timedelta(days=1)
    assert started.state is SessionState.STARTING
    assert second.snapshot().state is SessionState.CREATED


@pytest.mark.parametrize("config", [None, "s", 1])
def test_invalid_config(config: Any) -> None:
    with pytest.raises(ValueError):
        SessionLifecycle(config, SpyClock())


@pytest.mark.parametrize("clock", [None, object(), 1])
def test_invalid_clock(clock: Any) -> None:
    with pytest.raises(ValueError):
        SessionLifecycle(SessionConfig("s", Protocol.SSM), clock)
