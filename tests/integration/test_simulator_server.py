import asyncio

import pytest
from ssm_policy_fixtures_tcp import scripted_policy

from subaru_mcp.elm.driver import ElmDriver
from subaru_mcp.elm.protocol import detect_protocol
from subaru_mcp.simulator.ecu import VirtualEcu
from subaru_mcp.simulator.elm import VirtualElm
from subaru_mcp.simulator.server import SimulatorServer
from subaru_mcp.ssm.factory import create_ssm_transport
from subaru_mcp.transport.tcp import TcpTransport


def make_server(code="6"):
    ecu = VirtualEcu(
        ssm_id=b"123", rom_id=b"ABCDE", capabilities=b"\x01", memory={0xD9: 3}
    )
    return SimulatorServer(VirtualElm(ecu, protocol=code))


@pytest.mark.asyncio
async def test_fragmented_commands():
    server = make_server()
    await server.start()
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", server.port)
        try:
            writer.write(b"AT")
            await writer.drain()
            writer.write(b"I\rATE0\rATI\r")
            await writer.drain()
            assert (
                await asyncio.wait_for(reader.readuntil(b">"), 2)
                == b"ATI\rELM327 v1.5\r>"
            )
            assert await asyncio.wait_for(reader.readuntil(b">"), 2) == b"ATE0\rOK\r>"
            assert (
                await asyncio.wait_for(reader.readuntil(b">"), 2) == b"ELM327 v1.5\r>"
            )
            assert server.commands == ("ATI", "ATE0", "ATI")
        finally:
            writer.close()
            await writer.wait_closed()
    finally:
        await server.close()
        await server.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["3", "6"])
async def test_existing_stack(code):
    server = make_server(code)
    await server.start()
    wire = TcpTransport("127.0.0.1", server.port)
    try:
        await wire.connect()
        driver = ElmDriver(wire)
        for command in ("ATE0", "ATL0", "ATS0"):
            await driver.command(command)
        transport = create_ssm_transport(
            driver, await detect_protocol(driver), policy=scripted_policy()
        )
        assert (
            await transport.initialize()
            == (b"\xea" if code == "6" else b"\xff") + b"123ABCDE\x01"
        )
        assert await transport.read_address(0xD9) == b"\xe8\x03"
        await transport.close()
    finally:
        await wire.close()
        await server.close()
