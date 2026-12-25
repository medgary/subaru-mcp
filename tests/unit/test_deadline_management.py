from dataclasses import replace

import pytest

from subaru_mcp.registry.capability import CapabilityStatus, ResolvedParameter
from subaru_mcp.registry.model import (
    Capability,
    ParameterDefinition,
    Priority,
    Protocol,
)
from subaru_mcp.scheduler.deadline import advance_deadline, next_wakeup_ns
from subaru_mcp.scheduler.model import PollingTask, period_ns


def task(parameter_id="p70", due=0, hz=10, protocol=Protocol.SSM):
    definition = ParameterDefinition(
        parameter_id,
        "Parameter",
        "",
        protocol,
        0xD9 if protocol is Protocol.SSM else 0x0C,
        1 if protocol is Protocol.SSM else 2,
        "count",
        "identity" if protocol is Protocol.SSM else "obd_pid",
        Capability(55, 4) if protocol is Protocol.SSM else None,
        Priority.CRITICAL,
        hz,
        "synthetic",
    )
    return PollingTask(
        ResolvedParameter(definition, CapabilityStatus.SUPPORTED, "set"),
        period_ns(hz),
        due,
    )


@pytest.mark.parametrize(
    ("completed", "expected"),
    [
        (0, 100_000_000),
        (30_000_000, 100_000_000),
        (99_999_999, 100_000_000),
        (100_000_000, 200_000_000),
        (235_000_000, 300_000_000),
    ],
)
def test_advance(completed, expected):
    item = task()
    result = advance_deadline(item, completed_ns=completed)
    assert result.next_due_ns == expected
    assert result.parameter is item.parameter
    assert result.interval_ns == item.interval_ns
    assert result is not item
    assert item.next_due_ns == 0


def test_phase_and_large_time():
    item = task(due=10**30 + 7, hz=3)
    result = advance_deadline(item, completed_ns=item.next_due_ns + 10**30)
    assert result.next_due_ns > item.next_due_ns + 10**30
    assert (result.next_due_ns - item.next_due_ns) % item.interval_ns == 0
    assert result.next_due_ns <= item.next_due_ns + 10**30 + item.interval_ns


def test_repeated_no_drift():
    item = task(due=7, protocol=Protocol.OBD)
    for index in range(1, 11):
        item = advance_deadline(item, completed_ns=item.next_due_ns + 30_000_000)
        assert item.next_due_ns == 7 + index * 100_000_000


@pytest.mark.parametrize("completed", [-1, True, 0.0, None, "0", 9])
def test_invalid_completion(completed):
    with pytest.raises(ValueError):
        advance_deadline(task(due=10), completed_ns=completed)


def test_invalid_task():
    with pytest.raises(ValueError):
        advance_deadline(None, completed_ns=0)


def multibyte():
    item = task()
    definition = replace(item.parameter.definition, byte_length=2)
    return replace(item, parameter=replace(item.parameter, definition=definition))


def test_multibyte_advance():
    with pytest.raises(ValueError):
        advance_deadline(multibyte(), completed_ns=0)


@pytest.mark.parametrize("now", [0, 10**30])
def test_empty(now):
    assert next_wakeup_ns((), now_ns=now) is None


@pytest.mark.parametrize(("now", "expected"), [(0, 10), (10, 10), (11, 11)])
def test_wakeup(now, expected):
    items = (task("later", due=20), task("earlier", due=10))
    assert next_wakeup_ns(items, now_ns=now) == expected
    assert tuple(item.next_due_ns for item in items) == (20, 10)


@pytest.mark.parametrize("now", [-1, True, 0.0, None, "0"])
def test_invalid_now(now):
    with pytest.raises(ValueError):
        next_wakeup_ns((), now_ns=now)


@pytest.mark.parametrize("items", [None, [], "", (None,)])
def test_invalid_schedule(items):
    with pytest.raises(ValueError):
        next_wakeup_ns(items, now_ns=0)


@pytest.mark.parametrize(
    "invalid", [task(due=100), task("rpm", due=100, protocol=Protocol.OBD), None]
)
def test_validate_after_due(invalid):
    with pytest.raises(ValueError):
        next_wakeup_ns((task(), invalid), now_ns=0)


def test_multibyte_wakeup():
    with pytest.raises(ValueError):
        next_wakeup_ns((multibyte(),), now_ns=0)
