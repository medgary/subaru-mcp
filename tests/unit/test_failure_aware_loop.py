import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
from test_collection_loop import AdvancingWaiter, setup
from test_diagnostic_executor import task_for

from subaru_mcp.collector.loop import TelemetryCollectionLoop
from subaru_mcp.elm.driver import ElmResponseError
from subaru_mcp.registry.model import Protocol
from subaru_mcp.telemetry.quality import TelemetryFailure


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", list(Protocol))
async def test_success(protocol):
    config, clock, executor, _, read = setup(protocol)
    loop = TelemetryCollectionLoop(config, clock, executor, (task_for(protocol),))
    records = []

    async def publish(record):
        records.append(record)
        loop.request_stop()

    await loop.run_records(publish)
    assert len(records) == loop.next_sequence == read.await_count == 1
    assert records[0].sequence == 0
    assert loop.schedule()[0].next_due_ns > records[0].monotonic_ns


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "protocol,valid,continues",
    [
        (Protocol.OBD, True, True),
        (Protocol.OBD, False, False),
        (Protocol.OBD, None, False),
        (Protocol.SSM, True, False),
    ],
)
async def test_no_data(protocol, valid, continues):
    config, clock, executor, _, read = setup(protocol)
    error = ElmResponseError("NO DATA")
    read.side_effect = error
    loop = TelemetryCollectionLoop(
        config, clock, executor, (task_for(protocol),), waiter=AdvancingWaiter()
    )
    records = []
    provider = None if valid is None else Mock(return_value=valid)

    async def publish(record):
        records.append(record)
        if len(records) == 2:
            loop.request_stop()

    if continues:
        await asyncio.wait_for(loop.run_records(publish, session_valid=provider), 1)
    else:
        with pytest.raises(ElmResponseError) as caught:
            await loop.run_records(publish, session_valid=provider)
        assert caught.value is error
    assert (
        len(records)
        == loop.next_sequence
        == read.await_count
        == (2 if continues else 1)
    )
    assert all(isinstance(record, TelemetryFailure) for record in records)
    assert [record.sequence for record in records] == list(range(len(records)))
    if provider is not None:
        assert provider.call_count == (len(records) if protocol is Protocol.OBD else 0)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [TimeoutError("slow"), RuntimeError("unknown"), ElmResponseError("STOPPED")],
)
async def test_fatal(error):
    config, clock, executor, _, read = setup()
    read.side_effect = error
    loop = TelemetryCollectionLoop(config, clock, executor, (task_for(Protocol.OBD),))
    provider = Mock(return_value=True)
    publish = AsyncMock()
    with pytest.raises(type(error)) as caught:
        await loop.run_records(publish, session_valid=provider)
    assert caught.value is error
    assert publish.await_count == loop.next_sequence == read.await_count == 1
    provider.assert_not_called()


@pytest.mark.asyncio
async def test_cancel():
    config, clock, executor, _, read = setup()
    read.side_effect = asyncio.CancelledError()
    task = task_for(Protocol.OBD)
    loop = TelemetryCollectionLoop(config, clock, executor, (task,))
    publish = AsyncMock()
    with pytest.raises(asyncio.CancelledError):
        await loop.run_records(publish)
    assert loop.next_sequence == 0
    assert loop.schedule() == (task,)
    publish.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("first", ["run", "run_records"])
async def test_shared_one_shot(first):
    config, clock, executor, _, _ = setup()
    loop = TelemetryCollectionLoop(config, clock, executor, ())
    loop.request_stop()
    await getattr(loop, first)(AsyncMock())
    with pytest.raises(RuntimeError):
        await getattr(loop, "run_records" if first == "run" else "run")(AsyncMock())


@pytest.mark.asyncio
@pytest.mark.parametrize("where", ["publish", "provider"])
async def test_secondary(where):
    config, clock, executor, _, read = setup()
    primary = ElmResponseError("NO DATA")
    secondary = RuntimeError("secondary")
    read.side_effect = primary
    loop = TelemetryCollectionLoop(config, clock, executor, (task_for(Protocol.OBD),))
    publish = AsyncMock(side_effect=secondary if where == "publish" else None)
    provider = Mock(
        side_effect=secondary if where == "provider" else None, return_value=True
    )
    with pytest.raises(ElmResponseError) as caught:
        await loop.run_records(publish, session_valid=provider)
    assert caught.value is primary
    assert caught.value.__cause__ is secondary
    assert loop.next_sequence == publish.await_count == 1
