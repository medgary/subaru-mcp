"""Additional acceptance checks for immutable session metadata."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone

import pytest

from subaru_mcp.collector.model import SessionConfig, SessionSnapshot, SessionState
from subaru_mcp.registry.model import Protocol
from subaru_mcp.scheduler.overload import AgingPolicy

STAMP = datetime(2026, 1, 1, tzinfo=UTC)


def test_default_policy_independence():
    first = SessionConfig("one", Protocol.SSM)
    second = SessionConfig("two", Protocol.SSM)
    assert first.aging_policy == second.aging_policy == AgingPolicy()
    assert first.aging_policy is not second.aging_policy


def test_custom_policy_preserved():
    policy = AgingPolicy(low_ns=0)
    assert SessionConfig("one", Protocol.OBD, policy).aging_policy is policy


@pytest.mark.parametrize("protocol", list(Protocol))
def test_snapshot_identity_and_hash(protocol):
    snapshot = SessionSnapshot(" session ", protocol, SessionState.RUNNING, STAMP)
    assert snapshot.session_id == " session "
    assert snapshot.started_at is STAMP
    assert snapshot == replace(snapshot)
    assert hash(snapshot) == hash(replace(snapshot))


@pytest.mark.parametrize("bad", [None, "", "  ", 1, True])
def test_snapshot_invalid_id(bad):
    with pytest.raises(ValueError):
        SessionSnapshot(bad, Protocol.SSM, SessionState.CREATED)


@pytest.mark.parametrize("bad", [None, "obd", 1, True])
def test_snapshot_invalid_protocol(bad):
    with pytest.raises(ValueError):
        SessionSnapshot("one", bad, SessionState.CREATED)


def test_zero_offset_timezone_preserved():
    stamp = STAMP.astimezone(timezone(timedelta(0), "custom UTC"))
    snapshot = SessionSnapshot("one", Protocol.OBD, SessionState.STOPPED, stamp, stamp)
    assert snapshot.started_at is stamp
    assert snapshot.finished_at is stamp


def test_replace_revalidates_without_mutation():
    original = SessionSnapshot("one", Protocol.SSM, SessionState.RUNNING, STAMP)
    with pytest.raises(ValueError):
        replace(original, state=SessionState.FAILED)
    assert original.state is SessionState.RUNNING
    assert original.finished_at is None


def test_failed_snapshot_preserves_reason_and_backward_utc():
    finished = STAMP - timedelta(seconds=1)
    snapshot = SessionSnapshot(
        "one", Protocol.SSM, SessionState.FAILED, STAMP, finished, " error "
    )
    assert snapshot.failure_reason == " error "
    assert snapshot.finished_at is finished
