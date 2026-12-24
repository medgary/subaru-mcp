import asyncio
from contextlib import asynccontextmanager

import pytest

from subaru_mcp.simulator.ecu import VirtualEcu
from subaru_mcp.simulator.elm import VirtualElm
from subaru_mcp.simulator.faults import (
    Fault,
    FaultInjectionEngine,
    FaultKind,
    ScheduledFault,
)
from subaru_mcp.simulator.server import SimulatorServer

_RESPONSE = b"ATI\rELM327 v1.5\r>"


def make_server(fault):
    ecu = VirtualEcu(ssm_id=b"123", rom_id=b"ABCDE", capabilities=b"", memory={0xD9: 3})
    engine = FaultInjectionEngine((ScheduledFault(1, fault),))
    return SimulatorServer(VirtualElm(ecu), faults=engine), engine


@asynccontextmanager
async def connected(fault):
    server, engine = make_server(fault)
    await server.start()
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", server.port)
        try:
            yield server, engine, reader, writer
        finally:
            writer.close()
            await writer.wait_closed()
    finally:
        await asyncio.wait_for(server.close(), 2)


async def send(writer):
    writer.write(b"ATI\r")
    await writer.drain()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fault",
    [
        Fault(FaultKind.NORMAL),
        Fault(FaultKind.FRAGMENTATION, size=1),
        Fault(FaultKind.FRAGMENTATION, size=3),
    ],
)
async def test_complete_response(fault):
    async with connected(fault) as (server, engine, reader, writer):
        await send(writer)
        assert await asyncio.wait_for(reader.readuntil(b">"), 2) == _RESPONSE
        assert engine.request_count == 1
        assert server.commands == ("ATI",)


@pytest.mark.asyncio
async def test_delay():
    async with connected(Fault(FaultKind.DELAY, delay=0.1)) as (_, _, reader, writer):
        start = asyncio.get_running_loop().time()
        await send(writer)
        assert await asyncio.wait_for(reader.readuntil(b">"), 2) == _RESPONSE
        assert asyncio.get_running_loop().time() - start >= 0.09


@pytest.mark.asyncio
async def test_disconnect():
    async with connected(Fault(FaultKind.DISCONNECT)) as (_, engine, reader, writer):
        await send(writer)
        assert await asyncio.wait_for(reader.read(1), 2) == b""
        assert engine.request_count == 1


@pytest.mark.asyncio
async def test_no_response():
    async with connected(Fault(FaultKind.NO_RESPONSE)) as (_, engine, reader, writer):
        await send(writer)
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(reader.read(1), 0.1)
        assert engine.request_count == 1
        await send(writer)
        assert await asyncio.wait_for(reader.readuntil(b">"), 2) == _RESPONSE


@pytest.mark.asyncio
async def test_corruption():
    async with connected(Fault(FaultKind.CORRUPTION)) as (_, _, reader, writer):
        await send(writer)
        assert (
            await asyncio.wait_for(reader.readuntil(b">"), 2) == b"\xff" + _RESPONSE[1:]
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [3, 100])
async def test_truncation(size):
    async with connected(Fault(FaultKind.TRUNCATION, size=size)) as (
        _,
        _,
        reader,
        writer,
    ):
        await send(writer)
        expected = _RESPONSE[:-1][:size]
        assert await asyncio.wait_for(reader.readexactly(len(expected)), 2) == expected
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(reader.read(1), 0.1)


@pytest.mark.asyncio
async def test_close_during_delay():
    async with connected(Fault(FaultKind.DELAY, delay=30.0)) as (
        server,
        engine,
        reader,
        writer,
    ):
        await send(writer)
        async with asyncio.timeout(2):
            while engine.request_count == 0:
                await asyncio.sleep(0.001)
        await asyncio.wait_for(server.close(), 2)
        assert await asyncio.wait_for(reader.read(1), 2) == b""
