import asyncio

import pytest

from subaru_mcp.elm.driver import ElmDriver
from subaru_mcp.ssm.transport import SsmElmSession
from subaru_mcp.transport.tcp import TcpTransport


@pytest.mark.asyncio
async def test_tcp_configuration_fragmented_echo() -> None:
    commands: list[bytes] = []
    finished = asyncio.Event()

    async def handler(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            for _ in range(5):
                command = await reader.readuntil(b"\r")
                commands.append(command)
                writer.write(command + b"O")
                await writer.drain()
                await asyncio.sleep(0.005)
                writer.write(b"K\r>")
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
        session = SsmElmSession(ElmDriver(transport))
        try:
            await session.configure_can()
            assert commands == [
                b"ATSP6\r",
                b"ATCAF1\r",
                b"ATH0\r",
                b"ATSH7E0\r",
                b"ATCRA7E8\r",
            ]
        finally:
            await session.close()
        await asyncio.wait_for(finished.wait(), 2)
        assert not transport.connected
