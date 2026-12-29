import asyncio
from unittest.mock import patch

import pytest

from subaru_mcp.exceptions import (
    TransportDisconnected,
    TransportError,
    TransportTimeout,
)
from subaru_mcp.transport.tcp import TcpTransport


@pytest.mark.asyncio
async def test_connect_timeout() -> None:
    async def slow(*args: object, **kwargs: object) -> None:
        await asyncio.sleep(10)

    client = TcpTransport("127.0.0.1", 12345, timeout=0.02)

    with (
        patch("asyncio.open_connection", side_effect=slow),
        pytest.raises(TransportTimeout),
    ):
        await client.connect()

    assert not client.connected


@pytest.mark.asyncio
async def test_unavailable() -> None:
    client = TcpTransport("127.0.0.1", 12345)

    with (
        patch("asyncio.open_connection", side_effect=ConnectionRefusedError),
        pytest.raises(TransportError),
    ):
        await client.connect()

    assert not client.connected


@pytest.mark.asyncio
async def test_disconnected_operations() -> None:
    client = TcpTransport("127.0.0.1", 12345)
    with pytest.raises(TransportDisconnected):
        await client.write(b"test")
    with pytest.raises(TransportDisconnected):
        await client.read()
    await client.close()


@pytest.mark.asyncio
async def test_exchange_reconnect_and_eof() -> None:
    received = []

    async def handler(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            received.append(await reader.readexactly(4))
            writer.write(b"ABCD")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    client = TcpTransport("127.0.0.1", server.sockets[0].getsockname()[1])
    async with server:
        try:
            for _ in range(2):
                await client.connect()
                assert client.connected
                assert client.failure_close_times is None
                await client.write(b"\x00\xff\rX")
                data = bytearray()
                while len(data) < 4:
                    chunk = await client.read(2)
                    assert 0 < len(chunk) <= 2
                    data.extend(chunk)
                assert data == b"ABCD"
                with pytest.raises(TransportDisconnected):
                    await client.read()
                assert not client.connected
                times = client.failure_close_times
                assert times is not None and times[0] <= times[1]
                await client.close()
                assert client.failure_close_times == times
            assert received == [b"\x00\xff\rX"] * 2
        finally:
            if client.connected:
                await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [False, True])
async def test_read_failure_closes(cancel: bool) -> None:
    finished = asyncio.Event()

    async def handler(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            await reader.read()
        finally:
            writer.close()
            await writer.wait_closed()
            finished.set()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    client = TcpTransport("127.0.0.1", server.sockets[0].getsockname()[1], timeout=0.1)
    async with server:
        await client.connect()
        try:
            if cancel:
                task = asyncio.create_task(client.read())
                await asyncio.sleep(0)
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            else:
                with pytest.raises(TransportTimeout):
                    await client.read()
            assert not client.connected
            await asyncio.wait_for(finished.wait(), 2)
        finally:
            if client.connected:
                await client.close()
