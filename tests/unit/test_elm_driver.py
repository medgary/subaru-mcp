import asyncio
from collections import deque

import pytest

from subaru_mcp.elm.driver import (
    ElmCommandRejected,
    ElmDriver,
    ElmProtocolError,
    ElmResponseError,
)


class ScriptedTransport:
    def __init__(self, chunks: list[bytes]) -> None:
        self.chunks = deque(chunks)
        self.writes: list[bytes] = []
        self.connected = True

    async def connect(self) -> None:
        self.connected = True

    async def close(self) -> None:
        self.connected = False

    async def write(self, data: bytes) -> None:
        self.writes.append(data)
        await asyncio.sleep(0)

    async def read(self, max_bytes: int = 4096) -> bytes:
        await asyncio.sleep(0)
        if not self.chunks:
            await asyncio.sleep(60)
        return self.chunks.popleft()


@pytest.mark.asyncio
async def test_fragmented_echo() -> None:
    transport = ScriptedTransport([b"AT", b"I\rELM327 v1.5\r", b">"])
    assert await ElmDriver(transport).command("ATI") == ("ELM327 v1.5",)
    assert transport.writes == [b"ATI\r"]


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["", "ATZ\rATI", "04", "08", "ATSH7E0", "010C"])
async def test_forbidden(command: str) -> None:
    transport = ScriptedTransport([])
    with pytest.raises(ElmCommandRejected):
        await ElmDriver(transport).command(command)
    assert not transport.writes


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response", [b"?\r>", b"NO DATA\r>", b"STOPPED\r>", b"UNABLE TO CONNECT\r>"]
)
async def test_error(response: bytes) -> None:
    transport = ScriptedTransport([response])
    with pytest.raises(ElmResponseError):
        await ElmDriver(transport).command("ATI")


@pytest.mark.asyncio
@pytest.mark.parametrize("response", [b"\xff>", b"OK>junk", b">"])
async def test_malformed(response: bytes) -> None:
    transport = ScriptedTransport([response])
    with pytest.raises(ElmProtocolError):
        await ElmDriver(transport).command("ATI")
    assert not transport.connected


@pytest.mark.asyncio
async def test_oversize() -> None:
    transport = ScriptedTransport([b"123456789>"])
    with pytest.raises(ElmProtocolError):
        await ElmDriver(transport, max_response=8).command("ATI")
    assert not transport.connected


@pytest.mark.asyncio
async def test_timeout() -> None:
    transport = ScriptedTransport([b"partial"])
    with pytest.raises(TimeoutError):
        await ElmDriver(transport, timeout=0.01).command("ATI")
    assert not transport.connected


@pytest.mark.asyncio
async def test_serialization() -> None:
    transport = ScriptedTransport([b"ELM327\r>", b"OK\r>"])
    driver = ElmDriver(transport)
    assert await asyncio.gather(driver.command("ATI"), driver.command("ATE0")) == [
        ("ELM327",),
        ("OK",),
    ]
    assert transport.writes == [b"ATI\r", b"ATE0\r"]
