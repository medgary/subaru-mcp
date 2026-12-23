import pytest

from subaru_mcp.elm.driver import (
    ElmCommandRejected,
    ElmDriver,
    ElmProtocolError,
    ElmResponseError,
)
from subaru_mcp.obd.client import ObdClient, ObdReading


class ScriptedTransport:
    def __init__(self, reply: bytes) -> None:
        self.reply = reply
        self.writes: list[bytes] = []

    async def write(self, data: bytes) -> None:
        self.writes.append(data)

    async def read(self, size: int) -> bytes:
        result, self.reply = self.reply[:size], self.reply[size:]
        return result

    async def close(self) -> None:
        pass


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", [b"41 0C 1F 40\r>", b"410C1F40\r>"])
async def test_read(reply: bytes) -> None:
    transport = ScriptedTransport(reply)
    result = await ObdClient(ElmDriver(transport)).read(0x0C)
    assert result == ObdReading(0x0C, 2000.0, (reply[:-2].decode(),))
    assert transport.writes == [b"010C\r"]


@pytest.mark.asyncio
@pytest.mark.parametrize("pid", [-1, 0, 0x99, 256])
async def test_forbidden(pid: int) -> None:
    transport = ScriptedTransport(b"OK\r>")
    with pytest.raises(ElmCommandRejected):
        await ObdClient(ElmDriver(transport)).read(pid)
    assert transport.writes == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply",
    [
        b"410D50\r>",
        b"410C1F\r>",
        b"410C1F4000\r>",
        b"410CZZ40\r>",
        b"7F0111\r>",
        b"410C1F40\r410C1F40\r>",
    ],
)
async def test_invalid_response(reply: bytes) -> None:
    with pytest.raises(ElmProtocolError):
        await ObdClient(ElmDriver(ScriptedTransport(reply))).read(0x0C)


@pytest.mark.asyncio
async def test_no_data() -> None:
    with pytest.raises(ElmResponseError):
        await ObdClient(ElmDriver(ScriptedTransport(b"NO DATA\r>"))).read(0x0C)


@pytest.mark.asyncio
async def test_discover() -> None:
    transport = ScriptedTransport(b"410080100001\r>")
    assert await ObdClient(ElmDriver(transport)).discover() == frozenset({1, 12, 32})
    assert transport.writes == [b"0100\r"]
