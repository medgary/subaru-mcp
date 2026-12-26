import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock

import pytest

from subaru_mcp.collector.executor import DiagnosticReadingExecutor
from subaru_mcp.collector.model import SessionConfig
from subaru_mcp.obd.client import ObdClient, ObdReading
from subaru_mcp.registry.capability import CapabilityStatus, ResolvedParameter
from subaru_mcp.registry.model import (
    Capability,
    ParameterDefinition,
    Priority,
    Protocol,
)
from subaru_mcp.scheduler.model import PollingTask
from subaru_mcp.ssm.client import SsmClient, SsmReading
from subaru_mcp.telemetry.clock import ManualClock

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def task_for(protocol, length=1):
    obd = protocol is Protocol.OBD
    definition = ParameterDefinition(
        "rpm" if obd else "roughness",
        "Test",
        "",
        protocol,
        0x0C if obd else 0xD9,
        2 if obd else length,
        "rpm" if obd else "count",
        "obd_pid" if obd else "identity",
        None if obd else Capability(55, 4),
        Priority.CRITICAL,
        10,
        "fixture",
    )
    return PollingTask(
        ResolvedParameter(definition, CapabilityStatus.SUPPORTED, "fixture"),
        100_000_000,
        0,
    )


def setup(protocol):
    clock = Mock(wraps=ManualClock(utc_start=NOW, monotonic_start_ns=1000))
    client = Mock(spec=ObdClient if protocol is Protocol.OBD else SsmClient)
    if protocol is Protocol.SSM:
        client.require_definition = Mock(name="require_definition")
    read = client.read if protocol is Protocol.OBD else client.read_address
    executor = DiagnosticReadingExecutor(
        SessionConfig("session", protocol),
        clock,
        **(
            {"obd_client": client}
            if protocol is Protocol.OBD
            else {"ssm_client": client}
        ),
    )
    return executor, clock, client, read


@pytest.mark.parametrize("protocol", list(Protocol))
def test_constructor_no_activity(protocol):
    _, clock, client, _ = setup(protocol)
    assert clock.mock_calls == []
    assert client.mock_calls == []


@pytest.mark.parametrize("protocol", list(Protocol))
@pytest.mark.parametrize("mode", ["none", "both", "wrong", "invalid"])
def test_invalid_clients(protocol, mode):
    obd = Mock(spec=ObdClient)
    ssm = Mock(spec=SsmClient)
    options = {
        "none": {},
        "both": {"obd_client": obd, "ssm_client": ssm},
        "wrong": {"ssm_client": ssm}
        if protocol is Protocol.OBD
        else {"obd_client": obd},
        "invalid": {
            "obd_client" if protocol is Protocol.OBD else "ssm_client": object()
        },
    }
    with pytest.raises(ValueError):
        DiagnosticReadingExecutor(
            SessionConfig("s", protocol), ManualClock(utc_start=NOW), **options[mode]
        )


@pytest.mark.parametrize("config", [None, "s", 1])
def test_invalid_config(config):
    with pytest.raises(ValueError):
        DiagnosticReadingExecutor(
            config, ManualClock(utc_start=NOW), obd_client=Mock(spec=ObdClient)
        )


@pytest.mark.parametrize("clock", [None, object(), 1])
def test_invalid_clock(clock):
    with pytest.raises(ValueError):
        DiagnosticReadingExecutor(
            SessionConfig("s", Protocol.OBD), clock, obd_client=Mock(spec=ObdClient)
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", list(Protocol))
async def test_success(protocol):
    executor, clock, client, read = setup(protocol)
    task = task_for(protocol)
    obd = protocol is Protocol.OBD
    reading = (
        ObdReading(12, 2500.0, ("410C2710",))
        if obd
        else SsmReading(217, 17, b"\xe8\x11")
    )

    async def response(address):
        assert address == task.parameter.definition.address
        assert clock.monotonic_ns.call_count == 1
        assert clock.utc_now.call_count == 0
        clock.advance_ns(5000)
        return reading

    read.side_effect = response
    sample = await executor.execute(task, sequence=7)
    assert sample.session_id == "session"
    assert sample.sequence == 7
    assert sample.parameter_id == task.parameter.definition.id
    assert sample.protocol is protocol
    assert sample.unit == task.parameter.definition.unit
    assert sample.value == reading.value
    assert sample.raw == reading.raw
    assert sample.timestamp_utc == NOW + timedelta(microseconds=5)
    assert sample.monotonic_ns == 6000
    assert sample.latency_ns == 5000
    assert clock.monotonic_ns.call_count == 2
    assert clock.utc_now.call_count == 1
    read.assert_awaited_once_with(task.parameter.definition.address)
    assert len(client.mock_calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("sequence", [-1, True, 1.5, None, "1"])
async def test_invalid_sequence(sequence):
    executor, clock, client, _ = setup(Protocol.OBD)
    with pytest.raises(ValueError):
        await executor.execute(task_for(Protocol.OBD), sequence=sequence)
    assert clock.mock_calls == client.mock_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("task", [None, object(), task_for(Protocol.SSM)])
async def test_invalid_task(task):
    executor, clock, client, _ = setup(Protocol.OBD)
    with pytest.raises(ValueError):
        await executor.execute(task, sequence=0)
    assert clock.mock_calls == client.mock_calls == []


@pytest.mark.asyncio
async def test_multibyte_ssm():
    executor, clock, client, _ = setup(Protocol.SSM)
    with pytest.raises(ValueError):
        await executor.execute(task_for(Protocol.SSM, 2), sequence=0)
    assert clock.mock_calls == client.mock_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", list(Protocol))
@pytest.mark.parametrize(
    "error_type", [TimeoutError, ConnectionError, RuntimeError, asyncio.CancelledError]
)
async def test_client_exception(protocol, error_type):
    executor, clock, client, read = setup(protocol)
    error = error_type("test")
    read.side_effect = error
    with pytest.raises(error_type) as caught:
        await executor.execute(task_for(protocol), sequence=0)
    assert caught.value is error
    assert isinstance(read, AsyncMock)
    read.assert_awaited_once()
    assert len(client.mock_calls) == 1
    assert clock.monotonic_ns.call_count == 1
    assert clock.utc_now.call_count == 0


@pytest.mark.asyncio
async def test_mapping_error():
    executor, clock, client, read = setup(Protocol.OBD)
    read.return_value = ObdReading(5, 90.0, ("410582",))
    with pytest.raises(ValueError):
        await executor.execute(task_for(Protocol.OBD), sequence=0)
    assert clock.monotonic_ns.call_count == 2
    assert clock.utc_now.call_count == 1
    assert len(client.mock_calls) == 1
