import asyncio
from datetime import timedelta

import pytest
from test_diagnostic_executor import NOW, setup, task_for

from subaru_mcp.elm.driver import ElmProtocolError, ElmResponseError
from subaru_mcp.exceptions import (
    TransportDisconnected,
    TransportError,
    TransportTimeout,
)
from subaru_mcp.obd.client import ObdReading
from subaru_mcp.registry.mapping import RomRaiderMappingError
from subaru_mcp.registry.model import Protocol
from subaru_mcp.ssm.client import SsmReading
from subaru_mcp.ssm.codec import SsmCodecError
from subaru_mcp.telemetry.model import TelemetrySample
from subaru_mcp.telemetry.quality import FailureKind, TelemetryFailure


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", list(Protocol))
async def test_success(protocol):
    executor, clock, _, read = setup(protocol)
    reading = (
        ObdReading(12, 0, ("410C0000",))
        if protocol is Protocol.OBD
        else SsmReading(217, 0, b"\xe8\x00")
    )
    read.return_value = reading
    outcome = await executor.execute_record(task_for(protocol), sequence=7)
    assert isinstance(outcome.record, TelemetrySample)
    assert outcome.record.value == 0
    assert outcome.record.raw == reading.raw
    assert outcome.record.sequence == 7
    assert outcome.error is None
    read.assert_awaited_once()
    assert clock.monotonic_ns.call_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", list(Protocol))
@pytest.mark.parametrize(
    "error,kind",
    [
        (TransportTimeout("slow"), FailureKind.TIMEOUT),
        (TransportDisconnected("lost"), FailureKind.DISCONNECTED),
        (TransportError("io"), FailureKind.TRANSPORT_ERROR),
        (ElmResponseError("NO DATA"), FailureKind.NO_DATA),
        (ElmProtocolError("bad"), FailureKind.PROTOCOL_ERROR),
        (SsmCodecError("bad"), FailureKind.DECODE_ERROR),
        (RomRaiderMappingError("bad"), FailureKind.CONVERSION_ERROR),
        (RuntimeError(), FailureKind.UNKNOWN_ERROR),
    ],
)
async def test_failure(protocol, error, kind):
    executor, clock, _, read = setup(protocol)
    task = task_for(protocol)

    async def fail(address):
        clock.advance_ns(5000)
        raise error

    read.side_effect = fail
    outcome = await executor.execute_record(task, sequence=3)
    record = outcome.record
    assert isinstance(record, TelemetryFailure)
    assert outcome.error is error
    assert record.kind is kind
    assert record.reason == (str(error) or type(error).__name__)
    assert record.raw is None
    assert record.sequence == 3
    assert record.session_id == "session"
    assert record.parameter_id == task.parameter.definition.id
    assert record.protocol is protocol
    assert record.timestamp_utc == NOW + timedelta(microseconds=5)
    assert record.monotonic_ns == 6000
    assert record.latency_ns == 5000
    read.assert_awaited_once_with(task.parameter.definition.address)
    assert clock.monotonic_ns.call_count == 2
    assert clock.utc_now.call_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "task,sequence",
    [
        (None, 0),
        (task_for(Protocol.SSM), 0),
        (task_for(Protocol.OBD), True),
        (task_for(Protocol.OBD), -1),
    ],
)
async def test_validation(task, sequence):
    executor, clock, client, _ = setup(Protocol.OBD)
    with pytest.raises(ValueError):
        await executor.execute_record(task, sequence=sequence)
    assert clock.mock_calls == client.mock_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", list(Protocol))
async def test_cancel(protocol):
    executor, clock, _, read = setup(protocol)
    error = asyncio.CancelledError()
    read.side_effect = error
    with pytest.raises(asyncio.CancelledError) as caught:
        await executor.execute_record(task_for(protocol), sequence=0)
    assert caught.value is error
    assert clock.monotonic_ns.call_count == 1
    assert clock.utc_now.call_count == 0


@pytest.mark.asyncio
async def test_conversion_failure(monkeypatch):
    executor, _, _, read = setup(Protocol.SSM)
    reading = SsmReading(217, 17, b"\xe8\x11")
    read.return_value = reading
    error = RomRaiderMappingError("conversion")

    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr("subaru_mcp.telemetry.mapper.convert_u8", fail)
    outcome = await executor.execute_record(task_for(Protocol.SSM), sequence=0)
    assert outcome.error is error
    assert outcome.record.kind is FailureKind.CONVERSION_ERROR
    assert outcome.record.raw == reading.raw


@pytest.mark.asyncio
async def test_unexpected_mapper_error(monkeypatch):
    executor, _, _, read = setup(Protocol.OBD)
    read.return_value = ObdReading(12, 0, ("410C0000",))
    error = RuntimeError("mapper")

    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr("subaru_mcp.collector.executor.map_reading", fail)
    with pytest.raises(RuntimeError) as caught:
        await executor.execute_record(task_for(Protocol.OBD), sequence=0)
    assert caught.value is error


@pytest.mark.asyncio
@pytest.mark.parametrize("read_fails", [False, True])
async def test_finish_clock_error(read_fails):
    executor, clock, _, read = setup(Protocol.OBD)
    primary = TimeoutError("read")
    secondary = RuntimeError("clock")
    clock.utc_now.side_effect = secondary
    if read_fails:
        read.side_effect = primary
    else:
        read.return_value = ObdReading(12, 0, ("410C0000",))
    with pytest.raises(Exception) as caught:
        await executor.execute_record(task_for(Protocol.OBD), sequence=0)
    assert caught.value is (primary if read_fails else secondary)
    if read_fails:
        assert caught.value.__cause__ is secondary


@pytest.mark.asyncio
async def test_start_clock_error():
    executor, clock, client, _ = setup(Protocol.OBD)
    error = RuntimeError("clock")
    clock.monotonic_ns.side_effect = error
    with pytest.raises(RuntimeError) as caught:
        await executor.execute_record(task_for(Protocol.OBD), sequence=0)
    assert caught.value is error
    assert client.mock_calls == []
