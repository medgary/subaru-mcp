import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
from test_collection_loop import AdvancingWaiter, setup
from test_diagnostic_executor import task_for

from subaru_mcp.collector.loop import TelemetryCollectionLoop
from subaru_mcp.elm.driver import ElmResponseError
from subaru_mcp.obd.client import ObdReading
from subaru_mcp.registry.model import Protocol
from subaru_mcp.telemetry.model import TelemetrySample
from subaru_mcp.telemetry.quality import TelemetryFailure


@pytest.mark.asyncio
async def test_mixed_records():
    config, clock, executor, _, read = setup()
    read.side_effect = [
        ObdReading(12, 0, ("410C0000",)),
        ElmResponseError("NO DATA"),
        ObdReading(12, 2500, ("410C2710",)),
    ]
    loop = TelemetryCollectionLoop(
        config, clock, executor, (task_for(Protocol.OBD),), waiter=AdvancingWaiter()
    )
    records = []

    async def publish(record):
        records.append(record)
        assert loop.next_sequence == len(records)
        assert loop.schedule()[0].next_due_ns > record.monotonic_ns
        if len(records) == 3:
            loop.request_stop()

    await asyncio.wait_for(loop.run_records(publish, session_valid=lambda: True), 1)
    assert [type(record) for record in records] == [
        TelemetrySample,
        TelemetryFailure,
        TelemetrySample,
    ]
    assert [record.sequence for record in records] == [0, 1, 2]
    assert read.await_count == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("value", [1, None, "true"])
async def test_invalid_validity(value):
    config, clock, executor, _, read = setup()
    primary = ElmResponseError("NO DATA")
    read.side_effect = primary
    loop = TelemetryCollectionLoop(config, clock, executor, (task_for(Protocol.OBD),))
    publish = AsyncMock()
    with pytest.raises(ElmResponseError) as caught:
        await loop.run_records(publish, session_valid=Mock(return_value=value))
    assert caught.value is primary
    assert isinstance(primary.__cause__, ValueError)
    assert read.await_count == publish.await_count == loop.next_sequence == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("where", ["read", "publish"])
async def test_active_cancel(where):
    config, clock, executor, _, read = setup()
    entered = asyncio.Event()

    async def block(*args):
        entered.set()
        await asyncio.Event().wait()

    publish = AsyncMock(side_effect=block if where == "publish" else None)
    if where == "read":
        read.side_effect = block
    task = task_for(Protocol.OBD)
    loop = TelemetryCollectionLoop(config, clock, executor, (task,))
    running = asyncio.create_task(loop.run_records(publish))
    await asyncio.wait_for(entered.wait(), 1)
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running
    assert loop.next_sequence == (1 if where == "publish" else 0)
    assert publish.await_count == loop.next_sequence
    assert read.await_count == 1
    if where == "read":
        assert loop.schedule() == (task,)


@pytest.mark.asyncio
async def test_stop_during_read():
    config, clock, executor, _, read = setup()
    loop = TelemetryCollectionLoop(config, clock, executor, (task_for(Protocol.OBD),))

    async def response(address):
        loop.request_stop()
        return ObdReading(address, 0, ("410C0000",))

    read.side_effect = response
    publish = AsyncMock()
    await asyncio.wait_for(loop.run_records(publish), 1)
    assert read.await_count == publish.await_count == loop.next_sequence == 1


@pytest.mark.asyncio
async def test_empty_wait_and_concurrent_run():
    config, clock, executor, _, read = setup()
    entered = asyncio.Event()

    async def wait(**kwargs):
        entered.set()
        await kwargs["wake_event"].wait()

    waiter = Mock()
    waiter.wait = AsyncMock(side_effect=wait)
    loop = TelemetryCollectionLoop(config, clock, executor, (), waiter=waiter)
    publish = AsyncMock()
    running = asyncio.create_task(loop.run_records(publish))
    await asyncio.wait_for(entered.wait(), 1)
    try:
        with pytest.raises(RuntimeError):
            await loop.run(publish)
    finally:
        loop.request_stop()
        await asyncio.wait_for(running, 1)
    assert waiter.wait.await_count == 1
    assert read.await_count == publish.await_count == loop.next_sequence == 0
