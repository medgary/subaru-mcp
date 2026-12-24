import asyncio
from collections import deque

import pytest

from subaru_mcp.elm.driver import ElmDriver, ElmProtocolError, ElmResponseError
from subaru_mcp.obd.client import ObdClient
from subaru_mcp.obd.evidence import ObdCapabilityEvidence


class QaTransport:
    def __init__(self, *replies: bytes | None) -> None:
        self.replies = deque(replies)
        self.commands: list[bytes] = []
        self.pending: bytes | None = b""
        self.blocked = asyncio.Event()
        self.closed = False

    async def write(self, data: bytes) -> None:
        self.commands.append(data)
        self.pending = self.replies.popleft()

    async def read(self, size: int) -> bytes:
        if self.pending is None:
            self.blocked.set()
            await asyncio.Event().wait()
            raise AssertionError("Unexpected wakeup")
        result, self.pending = self.pending[:size], self.pending[size:]
        return result

    async def close(self) -> None:
        self.closed = True


@pytest.mark.asyncio
@pytest.mark.parametrize("second", [False, True])
@pytest.mark.parametrize("reverse", [False, True])
async def test_mixed_data(second: bool, reverse: bool) -> None:
    data = b"412000000000" if second else b"410000000001"
    lines = [data, b"NO DATA"]
    if reverse:
        lines.reverse()
    replies = [b"410000000001\r>"] if second else []
    transport = QaTransport(*replies, b"\r".join(lines) + b"\r>")
    with pytest.raises(ElmProtocolError):
        await ObdClient(ElmDriver(transport)).discover_evidence()
    assert transport.closed
    assert transport.commands == ([b"0100\r", b"0120\r"] if second else [b"0100\r"])


@pytest.mark.asyncio
@pytest.mark.parametrize("second", [False, True])
async def test_active_cancellation(second: bool) -> None:
    replies = [b"410000000001\r>"] if second else []
    transport = QaTransport(*replies, None)
    task = asyncio.create_task(ObdClient(ElmDriver(transport)).discover_evidence())
    try:
        await asyncio.wait_for(transport.blocked.wait(), 1)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert transport.closed
    assert transport.commands == ([b"0100\r", b"0120\r"] if second else [b"0100\r"])


@pytest.mark.asyncio
async def test_no_cache_and_no_third_group() -> None:
    transport = QaTransport(b"410000000001\r>", b"412000000001\r>", b"410000000000\r>")
    client = ObdClient(ElmDriver(transport))
    first = await client.discover_evidence()
    assert first == ObdCapabilityEvidence(b"\0\0\0\1", b"\0\0\0\1")
    assert await client.discover_evidence() == ObdCapabilityEvidence(bytes(4))
    assert transport.commands == [b"0100\r", b"0120\r", b"0100\r"]


@pytest.mark.asyncio
async def test_partial_then_legacy() -> None:
    transport = QaTransport(b"410000000001\r>", b"NO DATA\r>", b"410080000001\r>")
    client = ObdClient(ElmDriver(transport))
    assert await client.discover_evidence() == ObdCapabilityEvidence(b"\0\0\0\1")
    assert await client.discover() == frozenset({1, 32})
    assert not transport.closed


@pytest.mark.asyncio
async def test_legacy_no_data_still_raises() -> None:
    transport = QaTransport(b"NO DATA\r>")
    with pytest.raises(ElmResponseError, match="NO DATA"):
        await ObdClient(ElmDriver(transport)).discover()
    assert not transport.closed
