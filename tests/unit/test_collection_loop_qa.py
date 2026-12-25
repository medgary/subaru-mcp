import asyncio
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest
from test_collection_loop import AdvancingWaiter, setup
from test_diagnostic_executor import task_for

from subaru_mcp.collector.loop import TelemetryCollectionLoop
from subaru_mcp.collector.waiter import AsyncioCollectionWaiter
from subaru_mcp.registry.model import Priority, Protocol


@pytest.mark.asyncio
@pytest.mark.parametrize("aged", [False, True])
async def test_multiple_parameters_priority_and_aging(aged):
    config, clock, executor, _, read = setup()
    critical = task_for(Protocol.OBD)
    definition = replace(
        critical.parameter.definition, id="other_rpm", priority=Priority.LOW
    )
    low = replace(
        critical, parameter=replace(critical.parameter, definition=definition)
    )
    if aged:
        clock.advance_ns(3_000_000_000)
    loop = TelemetryCollectionLoop(
        config, clock, executor, (low, critical), waiter=AdvancingWaiter()
    )
    seen = []

    async def consume(sample):
        seen.append(sample.parameter_id)
        if len(seen) == 2:
            loop.request_stop()

    await asyncio.wait_for(loop.run(consume), 1)
    assert seen == ["rpm", "other_rpm"]
    assert read.await_count == 2
    assert loop.next_sequence == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["read", "callback"])
@pytest.mark.parametrize("cancel", [False, True])
async def test_active_stop_or_cancel(phase, cancel):
    config, clock, executor, _, read = setup()
    entered = asyncio.Event()
    release = asyncio.Event()
    original = read.side_effect
    loop = TelemetryCollectionLoop(config, clock, executor, (task_for(Protocol.OBD),))

    async def blocked_read(address):
        entered.set()
        await release.wait()
        return await original(address)

    async def consume(sample):
        if phase == "callback":
            entered.set()
            await release.wait()

    if phase == "read":
        read.side_effect = blocked_read
    callback = AsyncMock(side_effect=consume)
    running = asyncio.create_task(loop.run(callback))
    try:
        await asyncio.wait_for(entered.wait(), 1)
        if cancel:
            running.cancel()
            with pytest.raises(asyncio.CancelledError):
                await running
        else:
            loop.request_stop()
            await asyncio.sleep(0)
            assert not running.done()
            release.set()
            await asyncio.wait_for(running, 1)
        committed = not cancel or phase == "callback"
        assert loop.next_sequence == int(committed)
        assert callback.await_count == int(committed)
        assert read.await_count == 1
        assert loop.schedule()[0].next_due_ns == (300_000_000 if committed else 0)
        with pytest.raises(RuntimeError):
            await loop.run(callback)
    finally:
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("empty", [False, True])
async def test_idle_cancellation(empty):
    config, clock, executor, _, read = setup()
    tasks = () if empty else (replace(task_for(Protocol.OBD), next_due_ns=10**12),)
    loop = TelemetryCollectionLoop(config, clock, executor, tasks)
    callback = AsyncMock()
    running = asyncio.create_task(loop.run(callback))
    await asyncio.sleep(0)
    assert not running.done()
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running
    assert loop.schedule() == tasks
    assert loop.next_sequence == 0
    read.assert_not_called()
    callback.assert_not_called()


@pytest.mark.asyncio
async def test_callback_latency_does_not_shift_deadline():
    config, clock, executor, _, _ = setup()
    loop = TelemetryCollectionLoop(config, clock, executor, (task_for(Protocol.OBD),))
    samples = []

    async def consume(sample):
        samples.append(sample.monotonic_ns)
        if len(samples) == 1:
            clock.advance_ns(400_000_000)
        else:
            loop.request_stop()

    await asyncio.wait_for(loop.run(consume), 1)
    assert samples == [250_000_000, 900_000_000]
    assert loop.schedule()[0].next_due_ns == 1_000_000_000


@pytest.mark.asyncio
async def test_cooperative_yield_with_overdue_tasks():
    config, clock, executor, _, read = setup()
    loop = TelemetryCollectionLoop(config, clock, executor, (task_for(Protocol.OBD),))

    async def consume(sample):
        clock.advance_ns(100_000_000)

    running = asyncio.create_task(loop.run(consume))
    try:
        await asyncio.sleep(0)
        loop.request_stop()
        await asyncio.wait_for(running, 1)
        assert read.await_count == 1
    finally:
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)


def test_executor_properties_read_only():
    config, clock, executor, _, _ = setup()
    assert executor.config is config
    assert executor.clock is clock
    with pytest.raises(AttributeError):
        executor.config = config
    with pytest.raises(AttributeError):
        executor.clock = clock


@pytest.mark.asyncio
async def test_waiter_distant_deadline_interruptible():
    _, clock, _, _, _ = setup()
    event = asyncio.Event()
    running = asyncio.create_task(
        AsyncioCollectionWaiter().wait(
            deadline_ns=10**400, clock=clock, wake_event=event
        )
    )
    try:
        await asyncio.sleep(0)
        assert not running.done()
        event.set()
        await asyncio.wait_for(running, 1)
    finally:
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)
