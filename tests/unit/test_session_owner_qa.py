import asyncio
from dataclasses import replace
from unittest.mock import AsyncMock, Mock

import pytest
from test_collection_loop import setup
from test_session_owner import make

from subaru_mcp.collector.loop import TelemetryCollectionLoop
from subaru_mcp.collector.model import SessionState
from subaru_mcp.collector.owner import DiagnosticSessionOwner


@pytest.mark.asyncio
async def test_repeated_cancel_during_cleanup():
    owner, _, close, read = make()
    entered = asyncio.Event()
    release = asyncio.Event()

    async def cleanup():
        entered.set()
        await release.wait()

    close.side_effect = cleanup
    owner.request_stop()
    task = asyncio.create_task(owner.run(AsyncMock()))
    await asyncio.wait_for(entered.wait(), 1)
    for _ in range(3):
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        assert owner.snapshot().state is SessionState.STOPPING
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 1)
    close.assert_awaited_once()
    read.assert_not_awaited()
    assert owner.snapshot().state is SessionState.STOPPED


@pytest.mark.asyncio
async def test_stop_during_initialization_and_concurrent_run():
    owner, initialize, close, read = make()
    entered = asyncio.Event()
    release = asyncio.Event()

    async def init():
        entered.set()
        await release.wait()

    initialize.side_effect = init
    task = asyncio.create_task(owner.run(AsyncMock()))
    await asyncio.wait_for(entered.wait(), 1)
    with pytest.raises(RuntimeError):
        await owner.run(AsyncMock())
    owner.request_stop()
    release.set()
    await asyncio.wait_for(task, 1)
    read.assert_not_awaited()
    close.assert_awaited_once()
    assert owner.snapshot().state is SessionState.STOPPED


@pytest.mark.asyncio
async def test_cancel_publication():
    owner, _, close, read = make()
    entered = asyncio.Event()

    async def publish(record):
        entered.set()
        await asyncio.Future()

    task = asyncio.create_task(owner.run(publish))
    await asyncio.wait_for(entered.wait(), 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    read.assert_awaited_once()
    close.assert_awaited_once()
    assert owner.snapshot().state is SessionState.STOPPED


@pytest.mark.parametrize("mismatch", ["config", "clock"])
def test_mismatched_dependencies(mismatch):
    config, clock, executor, _, _ = setup()
    loop = TelemetryCollectionLoop(config, clock, executor, ())
    if mismatch == "config":
        config = replace(config, session_id="other")
    else:
        _, clock, _, _, _ = setup()
    with pytest.raises(ValueError, match="mismatch"):
        DiagnosticSessionOwner(
            config,
            clock,
            loop,
            initialize=AsyncMock(),
            close=AsyncMock(),
            session_valid=Mock(),
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["start", "finish"])
async def test_clock_failure_still_closes(phase):
    config, clock, executor, _, _ = setup()
    loop = TelemetryCollectionLoop(config, clock, executor, ())
    initialize, close = AsyncMock(), AsyncMock()
    owner = DiagnosticSessionOwner(
        config, clock, loop, initialize=initialize, close=close, session_valid=Mock()
    )
    error = RuntimeError("clock failed")
    original = clock.utc_now
    clock.utc_now = Mock(side_effect=error if phase == "start" else [original(), error])
    owner.request_stop()
    with pytest.raises(RuntimeError) as caught:
        await owner.run(AsyncMock())
    assert caught.value is error
    close.assert_awaited_once()
    assert owner.snapshot().state is (
        SessionState.CREATED if phase == "start" else SessionState.STOPPING
    )
