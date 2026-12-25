import asyncio
from datetime import UTC, datetime

import pytest

from subaru_mcp.collector.waiter import AsyncioCollectionWaiter
from subaru_mcp.telemetry.clock import ManualClock


@pytest.mark.asyncio
@pytest.mark.parametrize("deadline", [None, 0, 1000000000])
async def test_set_event_returns(deadline):
    event = asyncio.Event()
    event.set()
    clock = ManualClock(utc_start=datetime(2026, 1, 1, tzinfo=UTC))
    await asyncio.wait_for(
        AsyncioCollectionWaiter().wait(
            deadline_ns=deadline, clock=clock, wake_event=event
        ),
        1,
    )
    assert event.is_set()


@pytest.mark.asyncio
@pytest.mark.parametrize("deadline", [None, 1000000000])
async def test_wait_for_signal(deadline):
    event = asyncio.Event()
    clock = ManualClock(utc_start=datetime(2026, 1, 1, tzinfo=UTC))
    task = asyncio.create_task(
        AsyncioCollectionWaiter().wait(
            deadline_ns=deadline, clock=clock, wake_event=event
        )
    )
    await asyncio.sleep(0)
    try:
        assert not task.done()
        event.set()
        await asyncio.wait_for(task, 1)
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("deadline", [-1, True, 1.5, "1"])
async def test_invalid_deadline(deadline):
    clock = ManualClock(utc_start=datetime(2026, 1, 1, tzinfo=UTC))
    with pytest.raises(ValueError):
        await AsyncioCollectionWaiter().wait(
            deadline_ns=deadline, clock=clock, wake_event=asyncio.Event()
        )


@pytest.mark.asyncio
async def test_due_deadline():
    clock = ManualClock(utc_start=datetime(2026, 1, 1, tzinfo=UTC))
    await asyncio.wait_for(
        AsyncioCollectionWaiter().wait(
            deadline_ns=0, clock=clock, wake_event=asyncio.Event()
        ),
        1,
    )
