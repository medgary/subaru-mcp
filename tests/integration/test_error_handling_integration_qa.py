"""Extended acceptance of diagnostic failure and simulator shutdown."""

import asyncio

import pytest
from test_error_handling_integration import session

from subaru_mcp.collector.model import SessionState
from subaru_mcp.elm.driver import ElmResponseError
from subaru_mcp.exceptions import TransportDisconnected
from subaru_mcp.registry.model import Protocol
from subaru_mcp.simulator.diagnostic import DiagnosticScenario
from subaru_mcp.simulator.faults import Fault, FaultKind
from subaru_mcp.simulator.server import SimulatorServer
from subaru_mcp.telemetry.quality import FailureKind, TelemetryFailure


@pytest.mark.asyncio
@pytest.mark.parametrize("code,command", [("6", "A8000000D9"), ("3", "05A8000000D9")])
async def test_ssm_no_data(code, command, monkeypatch):
    async with session(Protocol.SSM, code) as (owner, scenario, server, wire, closes):
        monkeypatch.setattr(scenario.adapter, "exchange", lambda _: b"NO DATA\r>")
        records = []
        before = server.commands

        async def publish(record):
            records.append(record)

        with pytest.raises(ElmResponseError, match="NO DATA"):
            await asyncio.wait_for(owner.run(publish), 3)
        assert len(records) == 1
        assert isinstance(records[0], TelemetryFailure)
        assert records[0].kind is FailureKind.NO_DATA
        assert records[0].sequence == 0
        assert server.commands == (*before, command)
        assert owner.snapshot().state is SessionState.FAILED
        assert closes == [True] and not wire.connected


@pytest.mark.asyncio
@pytest.mark.parametrize("fatal", [False, True])
async def test_publication_failure(fatal):
    fault = Fault(FaultKind.DISCONNECT) if fatal else None
    async with session(Protocol.OBD, fault=fault) as (owner, _, server, wire, closes):
        before = server.commands
        error = RuntimeError("publication failed")
        records = []

        async def publish(record):
            records.append(record)
            raise error

        if fatal:
            with pytest.raises(TransportDisconnected) as caught:
                await asyncio.wait_for(owner.run(publish), 3)
            assert caught.value.__cause__ is error
        else:
            with pytest.raises(RuntimeError) as caught:
                await asyncio.wait_for(owner.run(publish), 3)
            assert caught.value is error
        assert len(records) == 1 and records[0].sequence == 0
        assert server.commands == (*before, "010C")
        assert owner.snapshot().state is SessionState.FAILED
        assert closes == [True] and not wire.connected


@pytest.mark.asyncio
async def test_initialization_failure():
    async with session(Protocol.OBD) as (owner, _, server, wire, closes):
        before = server.commands
        await wire.close()

        async def publish(record):
            pytest.fail(f"Unexpected record: {record!r}")

        with pytest.raises(AssertionError):
            await asyncio.wait_for(owner.run(publish), 3)
        assert server.commands == before
        assert owner.snapshot().state is SessionState.FAILED
        assert closes == [True] and not wire.connected


@pytest.mark.asyncio
async def test_concurrent_simulator_shutdown():
    scenario = DiagnosticScenario("healthy")
    server = SimulatorServer(scenario.adapter)
    await server.start()
    port = server.port
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        writer.write(b"ATI\r")
        await writer.drain()
        await asyncio.wait_for(reader.readuntil(b">"), 2)
        writer.close()
        await asyncio.wait_for(asyncio.gather(server.close(), server.close()), 2)
        await writer.wait_closed()
        await server.close()
        with pytest.raises(OSError):
            await asyncio.open_connection("127.0.0.1", port)
    finally:
        writer.close()
        await writer.wait_closed()
        await server.close()


@pytest.mark.asyncio
async def test_repeated_cancel_during_cleanup(monkeypatch):
    async with session(Protocol.OBD) as (owner, _, server, wire, closes):
        entered = asyncio.Event()
        release = asyncio.Event()
        original = wire.close

        async def delayed_close():
            entered.set()
            await release.wait()
            await original()

        monkeypatch.setattr(wire, "close", delayed_close)
        before = server.commands

        async def publish(record):
            owner.request_stop()

        task = asyncio.create_task(owner.run(publish))
        try:
            await asyncio.wait_for(entered.wait(), 2)
            for _ in range(3):
                task.cancel()
                await asyncio.sleep(0)
                assert not task.done()
        finally:
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, 2)
        assert owner.snapshot().state is SessionState.STOPPED
        assert closes == [True] and not wire.connected
        assert server.commands == (*before, "010C")
