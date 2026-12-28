"""M20.2. The real published schema and the Python model must agree."""

from copy import deepcopy

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from subaru_mcp.mcp.models import ExtendedStatus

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


def row(state, *, rule, failure, tasks=None):
    return dict(
        BASE,
        state=state,
        active_tasks=tasks,
        rule_status=rule,
        failure_category=failure,
    )


VALID_ROWS = {
    "idle": row("idle", rule=None, failure=None),
    "starting_before_capture": row("starting", rule=None, failure=None),
    "starting_after_capture": row("starting", rule="ready", failure=None),
    "running_disabled": row("running", rule="disabled", failure=None, tasks=[]),
    "running_unavailable": row(
        "running", rule="unavailable", failure=None, tasks=[TASK]
    ),
    "running_ready": row("running", rule="ready", failure=None, tasks=[]),
    "stopping": row("stopping", rule="ready", failure=None),
    "stopped": row("stopped", rule="ready", failure=None),
    "stopped_before_capture": row("stopped", rule=None, failure=None),
    "failed_before_capture": row("failed", rule=None, failure="discovery"),
    "failed_after_capture": row("failed", rule="ready", failure="collection"),
    "failed_storage": row("failed", rule="disabled", failure="storage"),
    "failed_unknown": row("failed", rule="unavailable", failure="unknown"),
}


def test_m20_2_both_fields_are_required_nullable_and_in_schema():
    schema = ExtendedStatus.model_json_schema()
    Draft202012Validator.check_schema(schema)
    for key in ("rule_status", "failure_category"):
        assert key in schema["properties"], key
        assert key in schema["required"], key
        assert "default" not in schema["properties"][key], key
        assert ExtendedStatus.model_fields[key].is_required(), key
        assert schema["properties"][key].get("anyOf"), key
    assert "active_tasks" in schema["required"]
    assert schema["additionalProperties"] is False


@pytest.mark.parametrize("case", sorted(VALID_ROWS))
def test_m20_2_valid_rows_pass_both_validators(case):
    current = VALID_ROWS[case]
    assert SCHEMA.is_valid(current), case
    parsed = ExtendedStatus.model_validate(current)
    assert parsed.rule_status == current["rule_status"], case
    assert parsed.failure_category == current["failure_category"], case


def _missing(key, base):
    changed = deepcopy(base)
    del changed[key]
    return changed


INVALID_ROWS = {
    "missing_rule_status": _missing("rule_status", VALID_ROWS["running_ready"]),
    "missing_failure_category": _missing(
        "failure_category", VALID_ROWS["failed_before_capture"]
    ),
    "rule_status_null_while_running": row("running", rule=None, failure=None, tasks=[]),
    "rule_status_code_while_idle": row("idle", rule="disabled", failure=None),
    "rule_status_invalid_enum": row("running", rule="waiting", failure=None, tasks=[]),
    "rule_status_wrong_type": row("running", rule=1, failure=None, tasks=[]),
    "failure_category_null_while_failed": row("failed", rule=None, failure=None),
    "failure_category_code_while_running": row(
        "running", rule="ready", failure="collection", tasks=[]
    ),
    "failure_category_code_while_stopped": row(
        "stopped", rule="ready", failure="storage"
    ),
    "failure_category_invalid_enum": row("failed", rule=None, failure="network"),
    "failure_category_wrong_type": row("failed", rule=None, failure=1),
    "extra_private_key": VALID_ROWS["running_ready"] | {"private": "PRIVATE_MARKER"},
    "running_tasks_null": row("running", rule="ready", failure=None, tasks=None),
    "idle_tasks_list": row("idle", rule=None, failure=None, tasks=[]),
    "active_task_invalid_interval": row(
        "running",
        rule="ready",
        failure=None,
        tasks=[TASK | {"interval_ns": "0"}],
    ),
    "active_task_extra_field": row(
        "running",
        rule="ready",
        failure=None,
        tasks=[TASK | {"private": "PRIVATE_MARKER"}],
    ),
}


@pytest.mark.parametrize("case", sorted(INVALID_ROWS))
def test_m20_2_invalid_rows_are_rejected_by_both_validators(case):
    current = INVALID_ROWS[case]
    assert not SCHEMA.is_valid(current), case
    with pytest.raises(ValidationError):
        ExtendedStatus.model_validate(current)


@pytest.mark.parametrize("count", [32, 33])
def test_m20_2_active_task_limit_is_preserved(count):
    tasks = [dict(TASK, parameter_id=f"p{i:02}") for i in range(count)]
    current = row("running", rule="ready", failure=None, tasks=tasks)
    assert SCHEMA.is_valid(current) == (count == 32)
    if count == 32:
        ExtendedStatus.model_validate(current)
    else:
        with pytest.raises(ValidationError):
            ExtendedStatus.model_validate(current)


def test_m20_2_running_requires_rule_status_message():
    with pytest.raises(ValidationError, match="running requires rule_status"):
        ExtendedStatus.model_validate(row("running", rule=None, failure=None, tasks=[]))


def test_m20_3_private_key_in_copy_is_rejected():
    good = VALID_ROWS["running_ready"]
    bad = good | {"private": "PRIVATE_KEY_MARKER"}
    assert bad != good
    assert not SCHEMA.is_valid(bad)
    with pytest.raises(ValidationError):
        ExtendedStatus.model_validate(bad)
