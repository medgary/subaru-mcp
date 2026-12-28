"""M04, M08 and M14. Validate both the wire schema and the Python boundary."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from subaru_mcp.collector.model import SessionState
from subaru_mcp.mcp.__main__ import simulator
from subaru_mcp.mcp.application import Application
from subaru_mcp.mcp.models import ExtendedStatus
from subaru_mcp.mcp.wire import MAX_BYTES, encode_result
from subaru_mcp.recording import RecordingService
from subaru_mcp.recording._run import RecordingRun

TASK = {
    "parameter_id": "rpm",
    "priority": "high",
    "target_hz": 1,
    "interval_ns": "1000000000",
}
BASE = {
    "session_id": "abc",
    "protocol": "obd",
    "revision": "0",
    "pending": False,
    "committed_revision": "0",
    "committed_polls": "0",
    "archive_status": "open",
}
SCHEMA = Draft202012Validator(ExtendedStatus.model_json_schema())
VISIBILITY = {
    "idle": (None, None),
    "starting": (None, None),
    "running": ("ready", None),
    "stopping": ("ready", None),
    "stopped": ("disabled", None),
    "failed": (None, "unknown"),
}


@pytest.mark.parametrize(
    "state", ["running", "idle", "starting", "stopping", "stopped", "failed"]
)
@pytest.mark.parametrize("tasks", [None, [], [TASK]])
def test_m04_state_contract(state, tasks):
    rule_status, failure_category = VISIBILITY[state]
    row = dict(
        BASE,
        state=state,
        active_tasks=tasks,
        rule_status=rule_status,
        failure_category=failure_category,
    )
    valid = (state == "running") == (tasks is not None)
    if valid:
        ExtendedStatus.model_validate(row)
    else:
        with pytest.raises(ValidationError):
            ExtendedStatus.model_validate(row)
    assert SCHEMA.is_valid(row) == valid


@pytest.mark.parametrize(
    "change",
    [
        {"interval_ns": "0"},
        {"interval_ns": 123},
        {"target_hz": True},
        {"private": "hidden"},
        {"priority": "other"},
    ],
)
def test_m04_nested_fields(change):
    row = dict(
        BASE,
        state="running",
        active_tasks=[TASK | change],
        rule_status="ready",
        failure_category=None,
    )
    assert not SCHEMA.is_valid(row)
    with pytest.raises(ValidationError):
        ExtendedStatus.model_validate(row)


@pytest.mark.parametrize("count", [32, 33])
def test_m14_task_limit(count):
    tasks = [dict(TASK, parameter_id=f"p{i:02}") for i in range(count)]
    row = dict(
        BASE,
        state="running",
        active_tasks=tasks,
        rule_status="ready",
        failure_category=None,
    )
    assert SCHEMA.is_valid(row) == (count == 32)
    if count == 32:
        ExtendedStatus.model_validate(row)
        assert len(encode_result(1, row)) <= MAX_BYTES
    else:
        with pytest.raises(ValidationError):
            ExtendedStatus.model_validate(row)


@pytest.mark.asyncio
async def test_m08_single_snapshot(tmp_path):
    rights = frozenset({"read"})
    profile = simulator("obd-can")
    path = tmp_path / "unused.db"
    service = RecordingService(path, profile=profile, permissions=rights)
    run = RecordingRun(path, profile)
    service._run = run
    run.started = True
    run.rule_status = "ready"
    run.owner = Mock()
    run.owner.snapshot.return_value = SimpleNamespace(state=SessionState.RUNNING)
    run.owner.configuration_snapshot.return_value = SimpleNamespace(
        pending=True, revision=7, tasks=()
    )
    result = await Application(service, rights, diagnostic_metadata=True).call(
        "get_status", {}
    )
    run.owner.configuration_snapshot.assert_called_once_with()
    assert (result["revision"], result["pending"], result["active_tasks"]) == (
        "7",
        True,
        [],
    )
    assert not path.exists()
