from dataclasses import FrozenInstanceError, replace

import pytest
from test_priority_selection import task

from subaru_mcp.registry.model import Priority, Protocol
from subaru_mcp.scheduler.deadline import advance_deadline
from subaru_mcp.scheduler.overload import AgingPolicy, select_next_fair
from subaru_mcp.scheduler.selection import select_next


@pytest.mark.parametrize("field", ["critical_ns", "high_ns", "normal_ns", "low_ns"])
@pytest.mark.parametrize("value", [-1, True, 1.5, None, "1"])
def test_invalid_policy(field, value):
    with pytest.raises(ValueError):
        AgingPolicy(**{field: value})


def test_defaults():
    policy = AgingPolicy()
    assert (policy.critical_ns, policy.high_ns, policy.normal_ns, policy.low_ns) == (
        250_000_000,
        500_000_000,
        1_000_000_000,
        2_000_000_000,
    )
    with pytest.raises(FrozenInstanceError):
        policy.low_ns = 0


def test_custom_policy():
    assert AgingPolicy(low_ns=0, critical_ns=10**30).low_ns == 0


def test_empty():
    assert select_next_fair((), now_ns=0) is None


def test_future():
    assert select_next_fair((task(due=1),), now_ns=0) is None


@pytest.mark.parametrize(
    "priority,threshold",
    [
        (Priority.HIGH, 500_000_000),
        (Priority.NORMAL, 1_000_000_000),
        (Priority.LOW, 2_000_000_000),
    ],
)
def test_threshold(priority, threshold):
    low = task("low", priority, 0)
    high = task("high", Priority.CRITICAL, threshold - 1)
    items = (low, high)
    assert select_next_fair(items, now_ns=threshold - 1) is high
    assert select_next_fair(items, now_ns=threshold) is low


def test_aged_earliest():
    low = task("low", Priority.LOW, 0)
    high = task("high", Priority.CRITICAL, 1)
    assert select_next_fair((high, low), now_ns=3_000_000_000) is low


def test_aged_ties():
    low = task("low", Priority.LOW)
    high = task("high", Priority.CRITICAL)
    other = task("other", Priority.CRITICAL)
    assert select_next_fair((low, other, high), now_ns=3_000_000_000) is other


def test_zero_threshold():
    low = task("low", Priority.LOW)
    high = task("high", Priority.CRITICAL)
    assert select_next_fair((high, low), now_ns=0, policy=AgingPolicy(low_ns=0)) is low


@pytest.mark.parametrize("now", [-1, True, 0.0, None])
def test_invalid_now(now):
    with pytest.raises(ValueError):
        select_next_fair((), now_ns=now)


@pytest.mark.parametrize("policy", [None, {}, 1])
def test_invalid_policy_argument(policy):
    with pytest.raises(ValueError):
        select_next_fair((), now_ns=0, policy=policy)


def test_duplicate_future():
    with pytest.raises(ValueError):
        select_next_fair((task(), task(due=100)), now_ns=0)


def test_mixed_protocol():
    with pytest.raises(ValueError):
        select_next_fair((task(), task("rpm", protocol=Protocol.OBD)), now_ns=0)


def test_sustained_overload():
    items = (task("critical"), task("low", Priority.LOW))
    counts = {"critical": 0, "low": 0}
    now = 0
    for _ in range(100):
        selected = select_next_fair(items, now_ns=now)
        assert selected is not None
        counts[selected.parameter.definition.id] += 1
        now += 150_000_000
        updated = advance_deadline(selected, completed_ns=now)
        assert updated.next_due_ns > now
        items = tuple(updated if item is selected else item for item in items)
    assert counts == {"critical": 50, "low": 50}


def test_critical_preference_under_load():
    low = task("low", Priority.LOW)
    definition = replace(low.parameter.definition, target_hz=1)
    low = replace(
        low,
        parameter=replace(low.parameter, definition=definition),
        interval_ns=1_000_000_000,
    )
    items = (task("critical"), low)
    counts = {"critical": 0, "low": 0}
    now = 0
    for _ in range(100):
        now = max(now, min(item.next_due_ns for item in items))
        selected = select_next_fair(items, now_ns=now)
        assert selected is not None
        counts[selected.parameter.definition.id] += 1
        now += 150_000_000
        updated = advance_deadline(selected, completed_ns=now)
        items = tuple(updated if item is selected else item for item in items)
    assert 0 < counts["low"] < counts["critical"]


def test_aging_prevents_starvation():
    initial = (task("critical_a"), task("critical_b"), task("low", Priority.LOW))
    for selector in (select_next, select_next_fair):
        items = initial
        now = 0
        low_count = 0
        for _ in range(100):
            selected = selector(items, now_ns=now)
            assert selected is not None
            low_count += selected.parameter.definition.id == "low"
            now += 150_000_000
            updated = advance_deadline(selected, completed_ns=now)
            items = tuple(updated if item is selected else item for item in items)
        if selector is select_next:
            assert low_count == 0
        else:
            assert low_count > 0
