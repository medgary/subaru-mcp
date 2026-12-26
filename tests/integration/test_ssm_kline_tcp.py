import asyncio

import pytest
from ssm_policy_fixtures_tcp import scripted_policy

from subaru_mcp.elm.driver import ElmDriver
from subaru_mcp.ssm.kline import SsmKlineTransport
from subaru_mcp.ssm.transport import SsmElmSession
from subaru_mcp.transport.tcp import TcpTransport


@pytest.mark.asyncio
async def test_kline_tcp_fragmented_exchange() -> None:
    commands: list[bytes] = []
    finished = asyncio.Event()
    replies = [b"OK\r>"] * 5 + [
        b"80 F0 10 0A FF 31 32 33 41 42 43 44 45 01 6F\r>",
        b"80F01002E8036D\r>",
    ]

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
        kline = SsmKlineTransport(
            SsmElmSession(ElmDriver(transport), policy=scripted_policy())
        )
        try:
            assert await kline.initialize() == bytes.fromhex("FF313233414243444501")
            assert await kline.read_address(0xD9) == b"\xe8\x03"
            assert commands == [
                b"ATSP3\r",
                b"ATIB48\r",
                b"ATH1\r",
                b"ATBI\r",
                b"ATSH8010F0\r",
                b"01BF\r",
                b"05A8000000D9\r",
            ]
        finally:
            await kline.close()
        await asyncio.wait_for(finished.wait(), 2)
        assert not transport.connected
