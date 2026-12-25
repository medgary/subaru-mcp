from dataclasses import replace

import pytest
from test_priority_selection import task

from subaru_mcp.registry.model import Priority, Protocol
from subaru_mcp.registry.resolved_catalog import ResolvedParameterCatalog
from subaru_mcp.scheduler.configuration import PollingOverride, reconfigure_schedule
from subaru_mcp.scheduler.deadline import advance_deadline, next_wakeup_ns
from subaru_mcp.scheduler.model import build_schedule
from subaru_mcp.scheduler.overload import AgingPolicy, select_next_fair
from subaru_mcp.scheduler.selection import select_next


@pytest.mark.parametrize(
    "priority,threshold",
    [
        (Priority.CRITICAL, 250_000_000),
        (Priority.HIGH, 500_000_000),
        (Priority.NORMAL, 1_000_000_000),
        (Priority.LOW, 2_000_000_000),
    ],
)
def test_exact_threshold(priority, threshold):
    old = task("old", priority)
    fresh = task("fresh", Priority.CRITICAL, threshold - 1)
    # For equal priority the old task already wins under strict selection.
    expected = old if priority is Priority.CRITICAL else fresh
    assert select_next_fair((fresh, old), now_ns=threshold - 1) is expected
    assert select_next_fair((fresh, old), now_ns=threshold) is old


def test_critical_threshold_observable():
    old = task("old", due=0)
    low = task("low", Priority.LOW, 1)
    policy = AgingPolicy(low_ns=0)
    assert select_next_fair((old, low), now_ns=249_999_999, policy=policy) is low
    assert select_next_fair((old, low), now_ns=250_000_000, policy=policy) is old


def test_stable_aged_tie():
    first, second = task("z"), task("a")
    for items in ((first, second), (second, first)):
        assert select_next_fair(items, now_ns=10**30) is items[0]


@pytest.mark.parametrize("protocol", [Protocol.SSM, Protocol.OBD])
def test_long_overload(protocol):
    initial = tuple(task(p.value, p, protocol=protocol) for p in Priority)
    items = initial
    counts = dict.fromkeys(Priority, 0)
    now = 0
    for _ in range(10_000):
        wake = next_wakeup_ns(items, now_ns=now)
        assert wake is not None
        now = wake
        selected = select_next_fair(items, now_ns=now)
        assert selected is not None
        counts[selected.parameter.definition.priority] += 1
        now += 150_000_000
        updated = advance_deadline(selected, completed_ns=now)
        assert now < updated.next_due_ns <= now + updated.interval_ns
        items = tuple(updated if item is selected else item for item in items)
    assert all(count > 0 for count in counts.values())
    assert sum(counts.values()) == 10_000
    assert all(item.next_due_ns == 0 for item in initial)
    assert all(item.parameter.definition.target_hz == 10 for item in items)


@pytest.mark.parametrize("protocol", [Protocol.SSM, Protocol.OBD])
def test_dynamic_configuration(protocol):
    critical = task("critical", protocol=protocol)
    low = task("low", Priority.LOW, protocol=protocol)
    catalog = ResolvedParameterCatalog((critical.parameter, low.parameter))
    items = build_schedule(catalog, protocol=protocol, start_ns=0)
    now = 600_000_000
    changed = reconfigure_schedule(
        items,
        catalog,
        (PollingOverride("low", priority=Priority.HIGH),),
        protocol=protocol,
        now_ns=now,
    )
    # A fresh critical task competes with the newly aged high task.
    fresh = replace(changed[0], next_due_ns=now)
    assert select_next_fair((fresh, changed[1]), now_ns=now) is changed[1]
    changed = reconfigure_schedule(
        (fresh, changed[1]),
        catalog,
        (PollingOverride("low", target_hz=1),),
        protocol=protocol,
        now_ns=now,
    )
    assert changed[1].next_due_ns == now + 1_000_000_000
    assert select_next_fair(changed, now_ns=now) is fresh
    assert items[1].parameter.definition.priority is Priority.LOW


def test_recovery_to_strict():
    low = task("low", Priority.LOW)
    high = task("high", due=2_000_000_000)
    now = 2_000_000_000
    assert select_next_fair((high, low), now_ns=now) is low
    updated = advance_deadline(low, completed_ns=now)
    items = (high, updated)
    assert select_next_fair(items, now_ns=now) is select_next(items, now_ns=now)


def test_large_schedule():
    items = tuple(task(f"p{i}", Priority.LOW, 500 - i) for i in range(500))
    assert select_next_fair(items, now_ns=10**30) is items[-1]
    assert select_next_fair(items, now_ns=0) is None


def test_zero_threshold_does_not_select_future():
    policy = AgingPolicy(0, 0, 0, 0)
    assert select_next_fair((task(due=1),), now_ns=0, policy=policy) is None
