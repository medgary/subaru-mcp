import asyncio

import pytest
from ssm_policy_fixtures_tcp import scripted_policy

from subaru_mcp.elm.driver import ElmDriver
from subaru_mcp.ssm.can import SsmCanTransport
from subaru_mcp.ssm.transport import SsmElmSession
from subaru_mcp.transport.tcp import TcpTransport


@pytest.mark.asyncio
async def test_can_tcp_fragmented_exchange() -> None:
    commands: list[bytes] = []
    finished = asyncio.Event()
    replies = [b"OK\r>"] * 5 + [b"00A\r0: EA3132334142\r1: 43444501\r>", b"E803\r>"]

    async def handler(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            for reply in replies:
                command = await reader.readuntil(b"\r")
                commands.append(command)
                writer.write(command + reply[:2])
                await writer.drain()
                await asyncio.sleep(0.005)
                writer.write(reply[2:])
                await writer.drain()
            await reader.read()
        finally:
            writer.close()
            await writer.wait_closed()
            finished.set()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    async with server:
        transport = TcpTransport("127.0.0.1", server.sockets[0].getsockname()[1])
        await transport.connect()
        can = SsmCanTransport(
            SsmElmSession(ElmDriver(transport), policy=scripted_policy())
        )
        try:
            assert await can.initialize() == bytes.fromhex("EA313233414243444501")
            assert await can.read_address(0xD9) == b"\xe8\x03"
            assert commands == [
                b"ATSP6\r",
                b"ATCAF1\r",
                b"ATH0\r",
                b"ATSH7E0\r",
                b"ATCRA7E8\r",
                b"AA\r",
                b"A8000000D9\r",
            ]
        finally:
            await can.close()
        await asyncio.wait_for(finished.wait(), 2)
        assert not transport.connected
