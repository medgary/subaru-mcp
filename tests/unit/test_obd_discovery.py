import asyncio
from collections import deque

import pytest

from subaru_mcp.elm.driver import (
    ElmCommandRejected,
    ElmDriver,
    ElmProtocolError,
    ElmResponseError,
)
from subaru_mcp.obd.client import ObdClient
from subaru_mcp.obd.evidence import ObdCapabilityEvidence


class ScriptedTransport:
    def __init__(self, *replies: bytes) -> None:
        self.replies = deque(replies)
        self.pending = b""
        self.writes: list[bytes] = []

    async def write(self, data: bytes) -> None:
        self.writes.append(data)
        self.pending = self.replies.popleft()

    async def read(self, size: int) -> bytes:
        result, self.pending = self.pending[:size], self.pending[size:]
        return result

    async def close(self) -> None:
        pass


@pytest.mark.asyncio
@pytest.mark.parametrize("first", [b"410000000000\r>", b"41 00 FF FF FF FE\r>"])
async def test_no_continuation(first: bytes) -> None:
    transport = ScriptedTransport(first)
    result = await ObdClient(ElmDriver(transport)).discover_evidence()
    assert result == ObdCapabilityEvidence(bytes.fromhex(first[:-2].decode())[2:])
    assert transport.writes == [b"0100\r"]


@pytest.mark.asyncio
@pytest.mark.parametrize("second", [b"412000002000\r>", b"41 20 00 00 00 01\r>"])
async def test_two_bitmaps(second: bytes) -> None:
    transport = ScriptedTransport(b"410080100001\r>", second)
    result = await ObdClient(ElmDriver(transport)).discover_evidence()
    assert result == ObdCapabilityEvidence(
        bytes.fromhex("80100001"), bytes.fromhex(second[:-2].decode())[2:]
    )
    assert transport.writes == [b"0100\r", b"0120\r"]


@pytest.mark.asyncio
async def test_first_no_data() -> None:
    transport = ScriptedTransport(b"NO DATA\r>")
    assert (
        await ObdClient(ElmDriver(transport)).discover_evidence()
        == ObdCapabilityEvidence()
    )
    assert transport.writes == [b"0100\r"]


@pytest.mark.asyncio
async def test_second_no_data() -> None:
    transport = ScriptedTransport(b"410000000001\r>", b"NO DATA\r>")
    assert await ObdClient(
        ElmDriver(transport)
    ).discover_evidence() == ObdCapabilityEvidence(bytes.fromhex("00000001"))
    assert transport.writes == [b"0100\r", b"0120\r"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply",
    [
        b"412000000001\r>",
        b"410000\r>",
        b"41000000000000\r>",
        b"4100ZZ000001\r>",
        b"410000000001\r410000000001\r>",
        b"7F0111\r>",
    ],
)
async def test_invalid_first(reply: bytes) -> None:
    transport = ScriptedTransport(reply)
    with pytest.raises(ElmProtocolError):
        await ObdClient(ElmDriver(transport)).discover_evidence()
    assert transport.writes == [b"0100\r"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply",
    [
        b"410000000001\r>",
        b"412000\r>",
        b"41200000000000\r>",
        b"4120ZZ000001\r>",
        b"412000000001\r412000000001\r>",
        b"7F0111\r>",
    ],
)
async def test_invalid_second(reply: bytes) -> None:
    transport = ScriptedTransport(b"410000000001\r>", reply)
    with pytest.raises(ElmProtocolError):
        await ObdClient(ElmDriver(transport)).discover_evidence()
    assert transport.writes == [b"0100\r", b"0120\r"]


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", [b"STOPPED\r>", b"?\r>", b"UNABLE TO CONNECT\r>"])
async def test_other_adapter_errors(reply: bytes) -> None:
    transport = ScriptedTransport(b"410000000001\r>", reply)
    with pytest.raises(ElmResponseError):
        await ObdClient(ElmDriver(transport)).discover_evidence()


@pytest.mark.asyncio
async def test_disconnect() -> None:
    transport = ScriptedTransport(b"410000000001\r>", b"")
    with pytest.raises(ElmProtocolError):
        await ObdClient(ElmDriver(transport)).discover_evidence()


@pytest.mark.asyncio
async def test_legacy_discover() -> None:
    transport = ScriptedTransport(b"410080100001\r>")
    assert await ObdClient(ElmDriver(transport)).discover() == frozenset({1, 12, 32})
    assert transport.writes == [b"0100\r"]


@pytest.mark.asyncio
async def test_allow_second_bitmap() -> None:
    transport = ScriptedTransport(b"412000002000\r>")
    assert await ElmDriver(transport).obd_command("0120") == ("412000002000",)
    assert transport.writes == [b"0120\r"]


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["0140", "0121", "04", "0120\r0100"])
async def test_other_commands_forbidden(command: str) -> None:
    transport = ScriptedTransport()
    with pytest.raises(ElmCommandRejected):
        await ElmDriver(transport).obd_command(command)
    assert not transport.writes


@pytest.mark.asyncio
async def test_bitmap_not_scalar() -> None:
    transport = ScriptedTransport()
    with pytest.raises(ElmCommandRejected):
        await ObdClient(ElmDriver(transport)).read(0x20)
    assert not transport.writes


class SlowTransport(ScriptedTransport):
    async def read(self, size: int) -> bytes:
        await asyncio.sleep(10)
        return await super().read(size)


@pytest.mark.asyncio
async def test_timeout() -> None:
    transport = SlowTransport(b"410000000001\r>")
    with pytest.raises(TimeoutError):
        await ObdClient(ElmDriver(transport, timeout=0.01)).discover_evidence()
