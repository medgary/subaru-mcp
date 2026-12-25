"""Acceptance contracts for immutable collector session values."""

from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta, timezone

import pytest

from subaru_mcp.collector.model import SessionConfig, SessionSnapshot, SessionState
from subaru_mcp.registry.model import Protocol
from subaru_mcp.scheduler.overload import AgingPolicy

STAMP = datetime(2026, 1, 1, tzinfo=UTC)


def test_states():
    assert tuple(s.value for s in SessionState) == (
        "created",
        "starting",
        "running",
        "stopping",
        "stopped",
        "failed",
    )


@pytest.mark.parametrize("protocol", list(Protocol))
def test_config(protocol):
    config = SessionConfig(" session ", protocol)
    assert config.session_id == " session "
    assert config.protocol is protocol
    assert config.aging_policy == AgingPolicy()
    assert hash(config) == hash(SessionConfig(" session ", protocol))


def test_custom_policy():
    policy = AgingPolicy(low_ns=0)
    assert SessionConfig("s", Protocol.SSM, policy).aging_policy is policy


@pytest.mark.parametrize("bad", [None, 1, True, "", "  "])
def test_invalid_id(bad):
    with pytest.raises(ValueError):
        SessionConfig(bad, Protocol.SSM)
    with pytest.raises(ValueError):
        SessionSnapshot(bad, Protocol.SSM, SessionState.CREATED)


@pytest.mark.parametrize("bad", [None, "ssm", 1, True])
def test_invalid_protocol(bad):
    with pytest.raises(ValueError):
        SessionConfig("s", bad)
    with pytest.raises(ValueError):
        SessionSnapshot("s", bad, SessionState.CREATED)


@pytest.mark.parametrize("bad", [None, {}, "default", 1])
def test_invalid_policy(bad):
    with pytest.raises(ValueError):
        SessionConfig("s", Protocol.SSM, bad)


@pytest.mark.parametrize("bad", [None, "created", 1, True])
def test_invalid_state(bad):
    with pytest.raises(ValueError):
        SessionSnapshot("s", Protocol.SSM, bad)


@pytest.mark.parametrize(
    "state,started,finished,reason",
    [
        (SessionState.CREATED, None, None, None),
        (SessionState.STARTING, STAMP, None, None),
        (SessionState.RUNNING, STAMP, None, None),
        (SessionState.STOPPING, STAMP, None, None),
        (SessionState.STOPPED, STAMP, STAMP, None),
        (SessionState.FAILED, STAMP, STAMP, " error "),
    ],
)
def test_valid_snapshot(state, started, finished, reason):
    snapshot = SessionSnapshot("s", Protocol.OBD, state, started, finished, reason)
    assert (
        snapshot.state,
        snapshot.started_at,
        snapshot.finished_at,
        snapshot.failure_reason,
    ) == (state, started, finished, reason)
    assert hash(snapshot) == hash(
        SessionSnapshot("s", Protocol.OBD, state, started, finished, reason)
    )


@pytest.mark.parametrize(
    "state,started,finished,reason",
    [
        (SessionState.CREATED, STAMP, None, None),
        (SessionState.CREATED, None, STAMP, None),
        (SessionState.CREATED, None, None, "error"),
        (SessionState.STARTING, None, None, None),
        (SessionState.RUNNING, None, None, None),
        (SessionState.STOPPING, None, None, None),
        (SessionState.RUNNING, STAMP, STAMP, None),
        (SessionState.STOPPING, STAMP, None, "error"),
        (SessionState.STOPPED, None, STAMP, None),
        (SessionState.STOPPED, STAMP, None, None),
        (SessionState.STOPPED, STAMP, STAMP, "error"),
        (SessionState.FAILED, None, STAMP, "error"),
        (SessionState.FAILED, STAMP, None, "error"),
        (SessionState.FAILED, STAMP, STAMP, None),
        (SessionState.FAILED, STAMP, STAMP, ""),
        (SessionState.FAILED, STAMP, STAMP, "  "),
        (SessionState.FAILED, STAMP, STAMP, 1),
    ],
)
def test_inconsistent_snapshot(state, started, finished, reason):
    with pytest.raises(ValueError):
        SessionSnapshot("s", Protocol.SSM, state, started, finished, reason)


@pytest.mark.parametrize(
    "bad",
    [
        "2026-01-01",
        0,
        STAMP.replace(tzinfo=None),
        STAMP.astimezone(timezone(timedelta(hours=1))),
    ],
)
def test_invalid_timestamps(bad):
    with pytest.raises(ValueError):
        SessionSnapshot("s", Protocol.SSM, SessionState.RUNNING, bad)
    with pytest.raises(ValueError):
        SessionSnapshot("s", Protocol.SSM, SessionState.STOPPED, STAMP, bad)


def test_utc_correction():
    earlier = STAMP - timedelta(seconds=1)
    snapshot = SessionSnapshot("s", Protocol.SSM, SessionState.STOPPED, STAMP, earlier)
    assert snapshot.finished_at is earlier


def test_frozen():
    config = SessionConfig("s", Protocol.SSM)
    snapshot = SessionSnapshot("s", Protocol.SSM, SessionState.CREATED)
    with pytest.raises(FrozenInstanceError):
        config.session_id = "other"
    with pytest.raises(FrozenInstanceError):
        snapshot.state = SessionState.RUNNING
