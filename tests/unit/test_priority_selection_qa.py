"""Independent reference ordering and schedule boundary checks."""

from random import Random

import pytest
from test_priority_selection import task

from subaru_mcp.registry.model import Priority, Protocol
from subaru_mcp.scheduler.selection import select_next


@pytest.mark.parametrize("protocol", [Protocol.SSM, Protocol.OBD])
@pytest.mark.parametrize("now", [0, 1, 50, 100, 10**30])
def test_reference_order(protocol, now):
    rng = Random(42)
    priorities = (Priority.CRITICAL, Priority.HIGH, Priority.NORMAL, Priority.LOW)
    items = tuple(
        task(f"p{i}", rng.choice(priorities), rng.randrange(101), protocol)
        for i in range(500)
    )
    before = tuple(
        (item.parameter, item.interval_ns, item.next_due_ns) for item in items
    )
    ready = sorted(
        (item for item in items if item.next_due_ns <= now),
        key=lambda item: (
            priorities.index(item.parameter.definition.priority),
            item.next_due_ns,
        ),
    )
    expected = ready[0] if ready else None
    assert select_next(items, now_ns=now) is expected
    assert select_next(items, now_ns=now) is expected
    assert (
        tuple((item.parameter, item.interval_ns, item.next_due_ns) for item in items)
        == before
    )


def test_large_stable_tie():
    items = tuple(task(f"p{i}", due=10**30) for i in range(500))
    assert select_next(items, now_ns=10**30 - 1) is None
    assert select_next(items, now_ns=10**30) is items[0]
    assert select_next(items[::-1], now_ns=10**30) is items[-1]


@pytest.mark.parametrize("now", [0, 100])
def test_invalid_tail_is_not_ignored(now):
    with pytest.raises(ValueError):
        select_next((task(), None), now_ns=now)


def test_duplicate_when_all_future():
    with pytest.raises(ValueError):
        select_next((task(due=1), task(due=2)), now_ns=0)


def test_mixed_protocol_when_all_future():
    with pytest.raises(ValueError):
        select_next((task(due=1), task("rpm", due=2, protocol=Protocol.OBD)), now_ns=0)
