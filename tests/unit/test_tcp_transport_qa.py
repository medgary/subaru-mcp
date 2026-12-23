import asyncio
from unittest.mock import AsyncMock, Mock, patch

import pytest

from subaru_mcp.exceptions import TransportError, TransportTimeout
from subaru_mcp.transport.tcp import TcpTransport


@pytest.mark.asyncio
async def test_fragmented_binary_and_close() -> None:
    release = asyncio.Event()
    finished = asyncio.Event()
    payload = b"\x00\xff\r\n"

    async def handler(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            assert await reader.readexactly(len(payload)) == payload
            writer.write(payload[:2])
            await writer.drain()
            await release.wait()
            writer.write(payload[2:])
            await writer.drain()
            assert await reader.read() == b""
        finally:
            writer.close()
            await writer.wait_closed()
            finished.set()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    client = TcpTransport("127.0.0.1", server.sockets[0].getsockname()[1])
    async with server:
        try:
            await client.connect()
            await client.connect()
            await client.write(payload)
            result = bytearray()
            while len(result) < 2:
                result.extend(await client.read(2 - len(result)))
            assert result == payload[:2]
            release.set()
            while len(result) < len(payload):
                result.extend(await client.read(1))
            assert result == payload
            await client.close()
            await client.close()
            assert not client.connected
            await asyncio.wait_for(finished.wait(), 2)
        finally:
            release.set()
            await client.close()


@pytest.mark.parametrize(
    "host,port,timeout",
    [
        ("", 1, 1.0),
        (" ", 1, 1.0),
        ("localhost", 0, 1.0),
        ("localhost", 65536, 1.0),
        ("localhost", 1, 0.0),
        ("localhost", 1, -1.0),
        ("localhost", 1, float("inf")),
        ("localhost", 1, float("nan")),
    ],
)
def test_invalid_endpoint(host: str, port: int, timeout: float) -> None:
    with pytest.raises(ValueError):
        TcpTransport(host, port, timeout=timeout)


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [0, -1])
async def test_invalid_read_size(size: int) -> None:
    with pytest.raises(ValueError):
        await TcpTransport("localhost", 1).read(size)


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["timeout", "cancel", "io"])
async def test_write_failure(failure: str) -> None:
    entered = asyncio.Event()

    async def drain() -> None:
        entered.set()
        if failure == "io":
            raise BrokenPipeError
        await asyncio.Event().wait()

    writer = Mock(spec=asyncio.StreamWriter)
    writer.is_closing.return_value = False
    writer.drain = AsyncMock(side_effect=drain)
    writer.wait_closed = AsyncMock()
    client = TcpTransport("localhost", 1, timeout=0.1)
    with patch(
        "asyncio.open_connection", return_value=(asyncio.StreamReader(), writer)
    ):
        await client.connect()
    task = asyncio.create_task(client.write(b"abc"))
    await asyncio.wait_for(entered.wait(), 1)
    if failure == "cancel":
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        expected = TransportTimeout if failure == "timeout" else TransportError
        with pytest.raises(expected):
            await task
    assert not client.connected
    writer.close.assert_called_once()
    writer.wait_closed.assert_awaited_once()


@pytest.mark.asyncio
async def test_read_io_error() -> None:
    reader = asyncio.StreamReader()
    reader.set_exception(ConnectionResetError())
    writer = Mock(spec=asyncio.StreamWriter)
    writer.is_closing.return_value = False
    writer.wait_closed = AsyncMock()
    client = TcpTransport("localhost", 1)
    with patch("asyncio.open_connection", return_value=(reader, writer)):
        await client.connect()
    with pytest.raises(TransportError):
        await client.read()
    assert not client.connected
    writer.close.assert_called_once()
