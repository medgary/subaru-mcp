import asyncio

import pytest
from ssm_policy_fixtures_tcp import scripted_policy

from subaru_mcp.elm.driver import ElmDriver
from subaru_mcp.elm.protocol import detect_protocol
from subaru_mcp.ssm.client import SsmClient, SsmReading
from subaru_mcp.ssm.factory import create_ssm_transport
from subaru_mcp.transport.tcp import TcpTransport


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["3", "6"])
async def test_client_tcp(code: str) -> None:
    commands: list[bytes] = []
    finished = asyncio.Event()
    if code == "6":
        config = [b"ATSP6", b"ATCAF1", b"ATH0", b"ATSH7E0", b"ATCRA7E8"]
        requests = [b"AA", b"A8000000D9"]
        data = [b"00A\r0: EA3132334142\r1: 43444501\r>", b"E803\r>"]
        identity = bytes.fromhex("EA313233414243444501")
    else:
        config = [b"ATSP3", b"ATIB48", b"ATH1", b"ATBI", b"ATSH8010F0"]
        requests = [b"01BF", b"05A8000000D9"]
        data = [b"80F0100AFF3132334142434445016F\r>", b"80F01002E8036D\r>"]
        identity = bytes.fromhex("FF313233414243444501")
    expected = [b"ATSP0", b"0100", b"ATDP", b"ATDPN"] + config + requests
    replies = (
        [b"OK\r>", b"410000000000\r>", b"Protocol\r>", b"A" + code.encode() + b"\r>"]
        + [b"OK\r>"] * 5
        + data
    )

    async def handler(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            for reply in replies:
                command = await reader.readuntil(b"\r")
                commands.append(command[:-1])
                writer.write(command + reply[:2])
                await writer.drain()
                await asyncio.sleep(0.001)
                writer.write(reply[2:])
                await writer.drain()
            await reader.read()
        finally:
            writer.close()
            await writer.wait_closed()
            finished.set()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    async with server:
        wire = TcpTransport("127.0.0.1", server.sockets[0].getsockname()[1])
        await wire.connect()
        driver = ElmDriver(wire)
        try:
            transport = create_ssm_transport(
                driver, await detect_protocol(driver), policy=scripted_policy()
            )
            client = SsmClient(transport)
            ecu = await client.initialize()
            assert ecu.ssm_id == identity[1:4]
            assert ecu.rom_id == identity[4:9]
            assert await client.read_address(0xD9) == SsmReading(0xD9, 3, b"\xe8\x03")
            await client.close()
        finally:
            await wire.close()
        await asyncio.wait_for(finished.wait(), 2)
        assert commands == expected
        assert not wire.connected
