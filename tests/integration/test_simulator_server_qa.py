import asyncio

import pytest

from subaru_mcp.elm.driver import ElmDriver
from subaru_mcp.obd.client import ObdClient
from subaru_mcp.probe import probe
from subaru_mcp.simulator.ecu import VirtualEcu
from subaru_mcp.simulator.elm import VirtualElm
from subaru_mcp.simulator.server import SimulatorServer
from subaru_mcp.transport.tcp import TcpTransport


def make_server():
    ecu = VirtualEcu(ssm_id=b"123", rom_id=b"ABCDE", capabilities=b"", memory={0xD9: 3})
    return SimulatorServer(VirtualElm(ecu, obd={12: b"\x1f\x40"}))


async def exchange(reader, writer, command):
    writer.write(command + b"\r")
    await writer.drain()
    return await asyncio.wait_for(reader.readuntil(b">"), 2)


@pytest.mark.asyncio
async def test_competing_client_and_shutdown():
    server = make_server()
    await server.start()
    reader, writer = await asyncio.open_connection("127.0.0.1", server.port)
    try:
        await exchange(reader, writer, b"ATI")
        other_reader, other_writer = await asyncio.open_connection(
            "127.0.0.1", server.port
        )
        try:
            assert await asyncio.wait_for(other_reader.read(), 2) == b""
        finally:
            other_writer.close()
            await other_writer.wait_closed()
        assert await exchange(reader, writer, b"ATE0") == b"ATE0\rOK\r>"
        await asyncio.wait_for(server.close(), 2)
        assert await asyncio.wait_for(reader.read(), 2) == b""
        await server.close()
    finally:
        writer.close()
        await writer.wait_closed()
        await server.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [b"X" * 4097 + b"\r", b"\xff\r"])
async def test_bad_input(payload):
    server = make_server()
    await server.start()
    reader, writer = await asyncio.open_connection("127.0.0.1", server.port)
    try:
        writer.write(payload)
        await writer.drain()
        assert await asyncio.wait_for(reader.read(), 2) == b""
        assert server.commands == ()
    finally:
        writer.close()
        await writer.wait_closed()
        await server.close()


@pytest.mark.asyncio
async def test_obd_stack():
    server = make_server()
    await server.start()
    wire = TcpTransport("127.0.0.1", server.port)
    try:
        await wire.connect()
        driver = ElmDriver(wire)
        await driver.command("ATE0")
        client = ObdClient(driver)
        assert await client.discover() == frozenset({12})
        assert (await client.read(12)).value == 2000
        snapshot = server.commands
        await client.read(12)
        assert server.commands == (*snapshot, "010C")
    finally:
        await wire.close()
        await server.close()


@pytest.mark.asyncio
async def test_probe_stack():
    server = make_server()
    await server.start()
    try:
        result = await probe(
            TcpTransport("127.0.0.1", server.port), detect_protocol=True
        )
        assert result["status"] == "ok"
        assert result["ecu_protocol"]["code"] == "6"
    finally:
        await server.close()
