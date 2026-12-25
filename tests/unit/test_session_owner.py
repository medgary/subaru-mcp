import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
from test_collection_loop import setup
from test_diagnostic_executor import task_for

from subaru_mcp.collector.loop import TelemetryCollectionLoop
from subaru_mcp.collector.model import SessionState
from subaru_mcp.collector.owner import DiagnosticSessionOwner
from subaru_mcp.registry.model import Protocol


def make():
    config, clock, executor, _, read = setup()
    loop = TelemetryCollectionLoop(config, clock, executor, (task_for(Protocol.OBD),))
    initialize, close = AsyncMock(), AsyncMock()
    owner = DiagnosticSessionOwner(
        config,
        clock,
        loop,
        initialize=initialize,
        close=close,
        session_valid=Mock(return_value=True),
    )
    return owner, initialize, close, read


@pytest.mark.asyncio
async def test_normal():
    owner, initialize, close, read = make()
    assert owner.snapshot().state is SessionState.CREATED

    async def publish(record):
        assert owner.snapshot().state is SessionState.RUNNING
        owner.request_stop()

    async def cleanup():
        assert owner.snapshot().state is SessionState.STOPPING

    close.side_effect = cleanup
    await owner.run(publish)
    assert owner.snapshot().state is SessionState.STOPPED
    initialize.assert_awaited_once()
    close.assert_awaited_once()
    read.assert_awaited_once()
    with pytest.raises(RuntimeError):
        await owner.run(publish)


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["initialize", "read", "publish", "close"])
async def test_failure(phase):
    owner, initialize, close, read = make()
    error = RuntimeError(phase)

    async def publish(record):
        if phase == "publish":
            raise error
        owner.request_stop()

    if phase != "publish":
        {"initialize": initialize, "read": read, "close": close}[
            phase
        ].side_effect = error
    with pytest.raises(RuntimeError) as caught:
        await owner.run(publish)
    assert caught.value is error
    assert owner.snapshot().state is SessionState.FAILED
    close.assert_awaited_once()


@pytest.mark.asyncio
async def test_primary():
    owner, _, close, read = make()
    primary = RuntimeError("read")
    read.side_effect = primary
    close.side_effect = RuntimeError("cleanup")
    with pytest.raises(RuntimeError) as caught:
        await owner.run(AsyncMock())
    assert caught.value is primary
    assert any("cleanup" in note for note in primary.__notes__)
    assert owner.snapshot().state is SessionState.FAILED


@pytest.mark.asyncio
async def test_pre_stop():
    owner, initialize, close, read = make()
    owner.request_stop()
    owner.request_stop()
    await owner.run(AsyncMock())
    initialize.assert_not_awaited()
    read.assert_not_awaited()
    close.assert_awaited_once()
    assert owner.snapshot().state is SessionState.STOPPED


@pytest.mark.asyncio
@pytest.mark.parametrize("cleanup_fails", [False, True])
async def test_cancel(cleanup_fails):
    owner, _, close, read = make()
    entered = asyncio.Event()

    async def blocked(*args):
        entered.set()
        await asyncio.Future()

    read.side_effect = blocked
    if cleanup_fails:
        close.side_effect = RuntimeError("cleanup")
    task = asyncio.create_task(owner.run(AsyncMock()))
    await asyncio.wait_for(entered.wait(), 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    close.assert_awaited_once()
    assert owner.snapshot().state is (
        SessionState.FAILED if cleanup_fails else SessionState.STOPPED
    )
