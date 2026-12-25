from dataclasses import replace

import pytest

from subaru_mcp.registry.capability import CapabilityStatus, ResolvedParameter
from subaru_mcp.registry.model import (
    Capability,
    ParameterDefinition,
    Priority,
    Protocol,
)
from subaru_mcp.scheduler.model import PollingTask, period_ns
from subaru_mcp.scheduler.selection import select_next


def task(parameter_id="p70", priority=Priority.CRITICAL, due=0, protocol=Protocol.SSM):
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
        priority,
        10,
        "synthetic",
    )
    return PollingTask(
        ResolvedParameter(definition, CapabilityStatus.SUPPORTED, "set"),
        period_ns(10),
        due,
    )


def test_empty():
    assert select_next((), now_ns=0) is None


def test_future():
    assert select_next((task(due=1),), now_ns=0) is None


@pytest.mark.parametrize("now", [10, 11, 10**30])
def test_due(now):
    item = task(due=10)
    assert select_next((item,), now_ns=now) is item


@pytest.mark.parametrize(
    ("higher", "lower"),
    [
        (Priority.CRITICAL, Priority.HIGH),
        (Priority.CRITICAL, Priority.NORMAL),
        (Priority.CRITICAL, Priority.LOW),
        (Priority.HIGH, Priority.NORMAL),
        (Priority.HIGH, Priority.LOW),
        (Priority.NORMAL, Priority.LOW),
    ],
)
def test_priority(higher, lower):
    first = task("first", lower, 0)
    second = task("second", higher, 10)
    assert select_next((first, second), now_ns=10) is second


def test_future_critical_does_not_block():
    low = task("low", Priority.LOW)
    assert select_next((task(due=1), low), now_ns=0) is low


def test_earliest_due():
    early = task("early", due=1)
    assert select_next((task(due=2), early), now_ns=3) is early


def test_stable_tie():
    first, second = task("z"), task("a")
    assert select_next((first, second), now_ns=0) is first
    assert select_next((second, first), now_ns=0) is second


def test_repeat_without_mutation():
    items = (task("first"), task("second"))
    before = tuple(items)
    assert select_next(items, now_ns=0) is items[0]
    assert select_next(items, now_ns=0) is items[0]
    assert items == before
    assert items[0].next_due_ns == 0


def test_obd():
    item = task(protocol=Protocol.OBD)
    assert select_next((item,), now_ns=0) is item


@pytest.mark.parametrize("now", [-1, True, 0.0, None, "0"])
def test_invalid_now(now):
    with pytest.raises(ValueError):
        select_next((), now_ns=now)


@pytest.mark.parametrize("items", [None, [], "", (None,)])
def test_invalid_tasks(items):
    with pytest.raises(ValueError):
        select_next(items, now_ns=0)


def test_duplicate_future():
    with pytest.raises(ValueError):
        select_next((task(), task(due=100)), now_ns=0)


def test_mixed_protocol_future():
    with pytest.raises(ValueError):
        select_next((task(), task("rpm", due=100, protocol=Protocol.OBD)), now_ns=0)


def test_multibyte_ssm():
    item = task()
    definition = replace(item.parameter.definition, byte_length=2)
    invalid = replace(item, parameter=replace(item.parameter, definition=definition))
    with pytest.raises(ValueError):
        select_next((invalid,), now_ns=0)
