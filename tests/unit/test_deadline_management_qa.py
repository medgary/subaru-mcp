"""Independent deadline oracle and scheduler integration checks."""

import pytest
from test_deadline_management import task

from subaru_mcp.registry.model import Protocol
from subaru_mcp.registry.resolved_catalog import ResolvedParameterCatalog
from subaru_mcp.scheduler.deadline import advance_deadline, next_wakeup_ns
from subaru_mcp.scheduler.model import build_schedule
from subaru_mcp.scheduler.selection import select_next


@pytest.mark.parametrize("hz", [0.001, 0.5, 1, 3, 10, 1_000_000_000])
@pytest.mark.parametrize("protocol", [Protocol.SSM, Protocol.OBD])
def test_deadline_against_iterative_oracle(hz, protocol):
    item = task(due=10**30 + 7, hz=hz, protocol=protocol)
    original = item
    for step in range(100):
        completed = item.next_due_ns + step * item.interval_ns // 7
        expected = item.next_due_ns + item.interval_ns
        while expected <= completed:
            expected += item.interval_ns
        updated = advance_deadline(item, completed_ns=completed)
        assert updated.next_due_ns == expected
        assert updated.parameter is original.parameter
        assert updated.interval_ns == original.interval_ns
        assert (updated.next_due_ns - original.next_due_ns) % item.interval_ns == 0
        item = updated
    assert original.next_due_ns == 10**30 + 7


@pytest.mark.parametrize("protocol", [Protocol.SSM, Protocol.OBD])
def test_scheduler_cycle(protocol):
    start = 10**30
    fast = task("fast", hz=10, protocol=protocol)
    slow = task("slow", hz=1, protocol=protocol)
    catalog = ResolvedParameterCatalog((fast.parameter, slow.parameter))
    original = build_schedule(catalog, protocol=protocol, start_ns=start)
    schedule = original
    now = start
    for _ in range(200):
        wake = next_wakeup_ns(schedule, now_ns=now)
        assert wake == max(now, min(item.next_due_ns for item in schedule))
        now = wake
        selected = select_next(schedule, now_ns=now)
        assert selected is not None
        now += 235_000_000
        updated = advance_deadline(selected, completed_ns=now)
        assert updated.next_due_ns > now
        assert updated.next_due_ns <= now + selected.interval_ns
        schedule = tuple(updated if item is selected else item for item in schedule)
    assert tuple(item.next_due_ns for item in original) == (start, start)
    assert tuple(item.parameter for item in schedule) == catalog.parameters()


def test_wakeup_large_future_schedule():
    items = tuple(task(f"p{i}", due=10**30 + i) for i in range(500, 0, -1))
    assert next_wakeup_ns(items, now_ns=10**30) == 10**30 + 1
    assert next_wakeup_ns(items, now_ns=10**30 + 501) == 10**30 + 501
    assert items[0].next_due_ns == 10**30 + 500


def test_extreme_missed_periods():
    item = task(due=7, hz=1_000_000_000)
    updated = advance_deadline(item, completed_ns=10**100)
    assert updated.next_due_ns == 10**100 + 1
