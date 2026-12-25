import asyncio
from dataclasses import FrozenInstanceError
from datetime import timedelta

import pytest
from test_diagnostic_executor import NOW, setup, task_for

from subaru_mcp.obd.client import ObdReading
from subaru_mcp.registry.model import Protocol
from subaru_mcp.ssm.client import SsmReading
from subaru_mcp.telemetry.model import TelemetrySample
from subaru_mcp.telemetry.quality import TelemetryFailure


@pytest.mark.asyncio
@pytest.mark.parametrize("message", ["", "  \t", "  actual error  "])
async def test_reason(message):
    executor, _, _, read = setup(Protocol.OBD)
    error = RuntimeError(message)
    read.side_effect = error
    outcome = await executor.execute_record(task_for(Protocol.OBD), sequence=0)
    assert outcome.error is error
    assert outcome.record.reason == (message if message.strip() else "RuntimeError")
    read.assert_awaited_once()


@pytest.mark.asyncio
async def test_backward_utc():
    executor, clock, _, read = setup(Protocol.OBD)
    corrected = NOW - timedelta(hours=1)

    async def fail(address):
        clock.advance_ns(9000)
        clock.set_utc(corrected)
        raise TimeoutError("slow")

    read.side_effect = fail
    outcome = await executor.execute_record(task_for(Protocol.OBD), sequence=0)
    assert outcome.record.timestamp_utc == corrected
    assert outcome.record.monotonic_ns == 10000
    assert outcome.record.latency_ns == 9000


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "target", ["classify_failure", "map_failure", "DiagnosticOutcome"]
)
async def test_secondary_failure(monkeypatch, target):
    executor, _, _, read = setup(Protocol.OBD)
    primary = TimeoutError("read")
    secondary = RuntimeError("record")
    read.side_effect = primary

    def fail(*args, **kwargs):
        raise secondary

    monkeypatch.setattr(f"subaru_mcp.collector.executor.{target}", fail)
    with pytest.raises(TimeoutError) as caught:
        await executor.execute_record(task_for(Protocol.OBD), sequence=0)
    assert caught.value is primary
    assert caught.value.__cause__ is secondary
    read.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", list(Protocol))
async def test_active_cancellation(protocol):
    executor, clock, _, read = setup(protocol)
    entered = asyncio.Event()
    blocked = asyncio.Event()

    async def response(address):
        entered.set()
        await blocked.wait()

    read.side_effect = response
    pending = asyncio.create_task(
        executor.execute_record(task_for(protocol), sequence=0)
    )
    await asyncio.wait_for(entered.wait(), timeout=1)
    pending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending
    assert clock.monotonic_ns.call_count == 1
    assert clock.utc_now.call_count == 0
    read.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", list(Protocol))
async def test_alternating_records(protocol):
    executor, _, _, read = setup(protocol)
    reading = (
        ObdReading(12, 0, ("410C0000",))
        if protocol is Protocol.OBD
        else SsmReading(217, 0, b"\xe8\x00")
    )
    error = TimeoutError("read")
    read.side_effect = [reading, error, reading]
    outcomes = [
        await executor.execute_record(task_for(protocol), sequence=index)
        for index in range(3)
    ]
    assert [item.record.sequence for item in outcomes] == [0, 1, 2]
    assert isinstance(outcomes[0].record, TelemetrySample)
    assert isinstance(outcomes[1].record, TelemetryFailure)
    assert isinstance(outcomes[2].record, TelemetrySample)
    assert outcomes[0].record.raw == outcomes[2].record.raw == reading.raw
    assert outcomes[1].record.raw is None
    assert outcomes[1].error is error
    assert read.await_count == 3
    with pytest.raises(FrozenInstanceError):
        outcomes[0].error = error


@pytest.mark.asyncio
async def test_multibyte_rejected():
    executor, clock, client, _ = setup(Protocol.SSM)
    with pytest.raises(ValueError):
        await executor.execute_record(task_for(Protocol.SSM, length=2), sequence=0)
    assert clock.mock_calls == client.mock_calls == []
