import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import AsyncMock, Mock, call

import pytest
from test_diagnostic_executor import task_for

from subaru_mcp.collector.executor import DiagnosticReadingExecutor
from subaru_mcp.collector.loop import TelemetryCollectionLoop
from subaru_mcp.collector.model import SessionConfig
from subaru_mcp.obd.client import ObdClient, ObdReading
from subaru_mcp.registry.model import Protocol
from subaru_mcp.ssm.client import SsmClient, SsmReading
from subaru_mcp.telemetry.clock import ManualClock


class AdvancingWaiter:
    async def wait(self, *, deadline_ns, clock, wake_event):
        if deadline_ns is None:
            await wake_event.wait()
        elif not wake_event.is_set():
            clock.advance_ns(max(0, deadline_ns - clock.monotonic_ns()))


def setup(protocol=Protocol.OBD):
    config = SessionConfig("session", protocol)
    clock = ManualClock(utc_start=datetime(2026, 1, 1, tzinfo=UTC))
    client = Mock(spec=ObdClient if protocol is Protocol.OBD else SsmClient)
    if protocol is Protocol.SSM:
        client.require_definition = Mock(name="require_definition")
    read = client.read if protocol is Protocol.OBD else client.read_address
    reading = (
        ObdReading(12, 2500.0, ("410C2710",))
        if protocol is Protocol.OBD
        else SsmReading(217, 17, b"\xe8\x11")
    )

    async def response(address):
        clock.advance_ns(250_000_000)
        return reading

    read.side_effect = response
    options = (
        {"obd_client": client} if protocol is Protocol.OBD else {"ssm_client": client}
    )
    executor = DiagnosticReadingExecutor(config, clock, **options)
    return config, clock, executor, client, read


@pytest.mark.parametrize("protocol", list(Protocol))
def test_initial_state(protocol):
    config, clock, executor, client, _ = setup(protocol)
    tasks = (task_for(protocol),)
    loop = TelemetryCollectionLoop(config, clock, executor, tasks)
    assert loop.schedule() == tasks
    assert loop.next_sequence == 0
    assert client.mock_calls == []


@pytest.mark.parametrize(
    "mode", ["duplicate", "mixed", "wrong", "list", "invalid", "multibyte"]
)
def test_invalid_schedule(mode):
    config, clock, executor, _, _ = setup(Protocol.SSM)
    task = task_for(Protocol.SSM)
    other = task_for(Protocol.OBD)
    tasks = {
        "duplicate": (task, task),
        "mixed": (task, other),
        "wrong": (other,),
        "list": [task],
        "invalid": (None,),
        "multibyte": (task_for(Protocol.SSM, 2),),
    }[mode]
    with pytest.raises(ValueError):
        TelemetryCollectionLoop(config, clock, executor, tasks)


@pytest.mark.parametrize(
    "mode",
    ["config", "clock", "executor", "waiter", "different_config", "different_clock"],
)
def test_invalid_dependencies(mode):
    config, clock, executor, _, _ = setup()
    kwargs = {}
    if mode == "config":
        config = None
    elif mode == "clock":
        clock = None
    elif mode == "executor":
        executor = None
    elif mode == "waiter":
        kwargs["waiter"] = object()
    elif mode == "different_config":
        config = replace(config, session_id="other")
    else:
        clock = ManualClock(utc_start=clock.utc_now())
    with pytest.raises(ValueError):
        TelemetryCollectionLoop(config, clock, executor, (), **kwargs)


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", list(Protocol))
async def test_sequential_reads(protocol):
    config, clock, executor, client, read = setup(protocol)
    task = task_for(protocol)
    loop = TelemetryCollectionLoop(
        config, clock, executor, (task,), waiter=AdvancingWaiter()
    )
    samples = []

    async def consume(sample):
        samples.append(sample)
        assert loop.next_sequence == len(samples)
        assert loop.schedule()[0].next_due_ns > sample.monotonic_ns
        if len(samples) == 3:
            loop.request_stop()

    await asyncio.wait_for(loop.run(consume), 1)
    assert [s.sequence for s in samples] == [0, 1, 2]
    assert [s.monotonic_ns for s in samples] == [250_000_000, 550_000_000, 850_000_000]
    assert read.await_count == 3
    assert task.next_due_ns == 0
    expected = call.read(12) if protocol is Protocol.OBD else call.read_address(217)
    assert client.mock_calls == [expected] * 3


@pytest.mark.asyncio
async def test_stop_before_run_and_one_shot():
    config, clock, executor, _, read = setup()
    loop = TelemetryCollectionLoop(config, clock, executor, (task_for(Protocol.OBD),))
    loop.request_stop()
    loop.request_stop()
    callback = AsyncMock()
    await loop.run(callback)
    read.assert_not_called()
    callback.assert_not_called()
    with pytest.raises(RuntimeError):
        await loop.run(callback)


@pytest.mark.asyncio
async def test_empty_schedule_stop_and_concurrent_run():
    config, clock, executor, _, read = setup()
    loop = TelemetryCollectionLoop(config, clock, executor, ())
    callback = AsyncMock()
    running = asyncio.create_task(loop.run(callback))
    await asyncio.sleep(0)
    try:
        assert not running.done()
        with pytest.raises(RuntimeError):
            await loop.run(callback)
        loop.request_stop()
        await asyncio.wait_for(running, 1)
        read.assert_not_called()
        callback.assert_not_called()
    finally:
        if not running.done():
            running.cancel()
        await asyncio.gather(running, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("where", ["read", "callback"])
async def test_failure_commit_boundary(where):
    config, clock, executor, _, read = setup()
    task = task_for(Protocol.OBD)
    loop = TelemetryCollectionLoop(config, clock, executor, (task,))
    error = RuntimeError("failure")
    callback = AsyncMock()
    if where == "read":
        read.side_effect = error
    else:
        callback.side_effect = error
    with pytest.raises(RuntimeError) as caught:
        await loop.run(callback)
    assert caught.value is error
    assert read.await_count == 1
    assert loop.next_sequence == (0 if where == "read" else 1)
    assert loop.schedule()[0].next_due_ns == (0 if where == "read" else 300_000_000)
