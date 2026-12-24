import asyncio
from contextlib import asynccontextmanager

import pytest

from subaru_mcp.elm.driver import ElmCommandRejected, ElmDriver, ElmProtocolError
from subaru_mcp.exceptions import TransportDisconnected, TransportTimeout
from subaru_mcp.simulator.ecu import VirtualEcu
from subaru_mcp.simulator.elm import VirtualElm
from subaru_mcp.simulator.faults import (
    Fault,
    FaultInjectionEngine,
    FaultKind,
    ScheduledFault,
)
from subaru_mcp.simulator.server import SimulatorServer
from subaru_mcp.transport.tcp import TcpTransport


@asynccontextmanager
async def running(*faults):
    ecu = VirtualEcu(ssm_id=b"123", rom_id=b"ABCDE", capabilities=b"", memory={0xD9: 3})
    engine = FaultInjectionEngine(
        tuple(ScheduledFault(i, f) for i, f in enumerate(faults, 1))
    )
    server = SimulatorServer(VirtualElm(ecu), faults=engine)
    await server.start()
    try:
        yield server, engine
    finally:
        await asyncio.wait_for(server.close(), 2)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("fault", "error"),
    [
        (Fault(FaultKind.DISCONNECT), TransportDisconnected),
        (Fault(FaultKind.CORRUPTION), ElmProtocolError),
        (Fault(FaultKind.NO_RESPONSE), (TimeoutError, TransportTimeout)),
        (Fault(FaultKind.TRUNCATION, size=3), (TimeoutError, TransportTimeout)),
        (Fault(FaultKind.DELAY, delay=1), (TimeoutError, TransportTimeout)),
    ],
)
async def test_driver_failure_closes_transport(fault, error):
    async with running(fault) as (server, engine):
        wire = TcpTransport("127.0.0.1", server.port, timeout=0.15)
        await wire.connect()
        try:
            with pytest.raises(error):
                await ElmDriver(wire, timeout=0.2).command("ATI")
            assert not wire.connected
            assert engine.request_count == 1
            assert server.commands == ("ATI",)
        finally:
            await wire.close()


@pytest.mark.asyncio
async def test_reconnect_after_disconnect():
    async with running(Fault(FaultKind.DISCONNECT)) as (server, engine):
        wire = TcpTransport("127.0.0.1", server.port)
        try:
            await wire.connect()
            with pytest.raises(TransportDisconnected):
                await ElmDriver(wire).command("ATI")
            await wire.connect()
            assert await ElmDriver(wire).command("ATI") == ("ELM327 v1.5",)
            assert engine.request_count == 2
        finally:
            await wire.close()


@pytest.mark.asyncio
async def test_restart_preserves_counter():
    async with running(Fault(FaultKind.DISCONNECT)) as (server, engine):
        for expected in (1, 2):
            wire = TcpTransport("127.0.0.1", server.port)
            await wire.connect()
            try:
                if expected == 1:
                    with pytest.raises(TransportDisconnected):
                        await ElmDriver(wire).command("ATI")
                else:
                    assert await ElmDriver(wire).command("ATI") == ("ELM327 v1.5",)
                assert engine.request_count == expected
            finally:
                await wire.close()
            await server.close()
            await server.start()


@pytest.mark.asyncio
async def test_rejected_driver_command_not_counted():
    async with running() as (server, engine):
        wire = TcpTransport("127.0.0.1", server.port)
        await wire.connect()
        try:
            with pytest.raises(ElmCommandRejected):
                await ElmDriver(wire).command("B000000001")
            assert engine.request_count == 0
            assert server.commands == ()
        finally:
            await wire.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [b"\xff\r", b"X" * 4097 + b"\r"])
async def test_invalid_input_not_counted(payload):
    async with running() as (server, engine):
        reader, writer = await asyncio.open_connection("127.0.0.1", server.port)
        try:
            writer.write(payload)
            await writer.drain()
            assert await asyncio.wait_for(reader.read(), 2) == b""
            assert engine.request_count == 0
            assert server.commands == ()
        finally:
            writer.close()
            await writer.wait_closed()


@pytest.mark.asyncio
async def test_competing_connection_not_counted():
    async with running() as (server, engine):
        reader, writer = await asyncio.open_connection("127.0.0.1", server.port)
        try:
            writer.write(b"ATI\r")
            await writer.drain()
            await asyncio.wait_for(reader.readuntil(b">"), 2)
            other_reader, other_writer = await asyncio.open_connection(
                "127.0.0.1", server.port
            )
            try:
                assert await asyncio.wait_for(other_reader.read(), 2) == b""
                assert engine.request_count == 1
            finally:
                other_writer.close()
                await other_writer.wait_closed()
        finally:
            writer.close()
            await writer.wait_closed()


@pytest.mark.asyncio
async def test_close_immediately_after_connect():
    async with running() as (server, engine):
        for _ in range(10):
            reader, writer = await asyncio.open_connection("127.0.0.1", server.port)
            try:
                await asyncio.wait_for(server.close(), 2)
                assert await asyncio.wait_for(reader.read(), 2) == b""
            finally:
                writer.close()
                await writer.wait_closed()
            await server.start()
        assert engine.request_count == 0
