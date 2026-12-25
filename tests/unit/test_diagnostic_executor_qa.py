import asyncio
from dataclasses import replace
from datetime import timedelta

import pytest
from test_diagnostic_executor import NOW, setup, task_for

from subaru_mcp.obd.client import ObdReading
from subaru_mcp.registry.model import Protocol
from subaru_mcp.ssm.client import SsmReading


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("conversion", "expected"),
    [
        ("identity", 128),
        ("percent_u8", 128 * 100 / 255),
        ("temperature_offset_40", 88),
        ("signed_percent_u8", 0),
    ],
)
async def test_ssm_conversions(conversion, expected):
    executor, _, _, read = setup(Protocol.SSM)
    task = task_for(Protocol.SSM)
    definition = replace(task.parameter.definition, conversion=conversion)
    task = replace(task, parameter=replace(task.parameter, definition=definition))
    read.return_value = SsmReading(217, 128, b"\xe8\x80")
    sample = await executor.execute(task, sequence=0)
    assert sample.value == pytest.approx(expected)
    assert sample.raw == b"\xe8\x80"
    read.assert_awaited_once_with(217)


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["start", "finish", "utc"])
async def test_clock_exception(phase):
    executor, clock, client, read = setup(Protocol.OBD)
    error = RuntimeError("clock failed")
    read.return_value = ObdReading(12, 0, ("410C0000",))
    if phase == "start":
        clock.monotonic_ns.side_effect = error
    elif phase == "finish":
        clock.monotonic_ns.side_effect = [1000, error]
    else:
        clock.utc_now.side_effect = error
    with pytest.raises(RuntimeError) as caught:
        await executor.execute(task_for(Protocol.OBD), sequence=0)
    assert caught.value is error
    assert read.await_count == (0 if phase == "start" else 1)
    assert len(client.mock_calls) == read.await_count


@pytest.mark.asyncio
async def test_utc_correction():
    executor, clock, _, read = setup(Protocol.OBD)

    async def response(_address):
        clock.advance_ns(5000)
        clock.set_utc(NOW - timedelta(days=1))
        return ObdReading(12, 0, ("410C0000",))

    read.side_effect = response
    sample = await executor.execute(task_for(Protocol.OBD), sequence=0)
    assert sample.timestamp_utc == NOW - timedelta(days=1)
    assert sample.latency_ns == 5000
    assert sample.monotonic_ns == 6000


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", list(Protocol))
async def test_active_cancellation(protocol):
    executor, clock, client, read = setup(protocol)
    entered = asyncio.Event()
    blocked = asyncio.Event()

    async def response(_address):
        entered.set()
        await blocked.wait()

    read.side_effect = response
    pending = asyncio.create_task(executor.execute(task_for(protocol), sequence=0))
    try:
        await asyncio.wait_for(entered.wait(), timeout=2)
    finally:
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending
    read.assert_awaited_once()
    assert len(client.mock_calls) == 1
    assert clock.monotonic_ns.call_count == 1
    assert clock.utc_now.call_count == 0


@pytest.mark.asyncio
async def test_repeated_execution_preserves_task():
    executor, clock, client, read = setup(Protocol.OBD)
    task = task_for(Protocol.OBD)
    original = replace(task)

    async def response(_address):
        clock.advance_ns(5000)
        return ObdReading(12, 0, ("410C0000",))

    read.side_effect = response
    first = await executor.execute(task, sequence=0)
    second = await executor.execute(task, sequence=9)
    assert first.sequence == 0
    assert second.sequence == 9
    assert first.monotonic_ns == 6000
    assert second.monotonic_ns == 11000
    assert first.latency_ns == second.latency_ns == 5000
    assert task == original
    assert read.await_count == len(client.mock_calls) == 2
