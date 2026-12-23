import pytest

from subaru_mcp.elm.driver import ElmDriver, ElmProtocolError, ElmResponseError
from subaru_mcp.elm.protocol import detect_protocol


class ScriptedTransport:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.commands = []

    async def write(self, data):
        self.commands.append(data)

    async def read(self, max_bytes=4096):
        return next(self.replies)

    async def close(self):
        pass


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("code", "family"),
    [("A6", "CAN"), ("A3", "K-Line"), ("A5", "K-Line"), ("6", "CAN")],
)
async def test_detection(code, family):
    transport = ScriptedTransport(
        [
            b"OK\r>",
            b"SEARCHING...\r41 00 BE 3E B8 13\r>",
            b"Example protocol\r>",
            code.encode() + b"\r>",
        ]
    )
    result = await detect_protocol(ElmDriver(transport))
    assert result == {
        "name": "Example protocol",
        "code": code[-1],
        "automatic": code.startswith("A"),
        "family": family,
    }
    assert transport.commands == [b"ATSP0\r", b"0100\r", b"ATDP\r", b"ATDPN\r"]


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", [b"NO DATA\r>", b"UNABLE TO CONNECT\r>"])
async def test_no_ecu(reply):
    transport = ScriptedTransport([b"OK\r>", reply])
    with pytest.raises(ElmResponseError):
        await detect_protocol(ElmDriver(transport))
    assert transport.commands == [b"ATSP0\r", b"0100\r"]


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", [b"OK\r>", b"4100BE\r>", b"7F0111\r>"])
async def test_invalid_pid(reply):
    transport = ScriptedTransport([b"OK\r>", reply])
    with pytest.raises(ElmProtocolError):
        await detect_protocol(ElmDriver(transport))
    assert transport.commands == [b"ATSP0\r", b"0100\r"]


@pytest.mark.asyncio
@pytest.mark.parametrize("code", [b"A0", b"XYZ"])
async def test_invalid_protocol(code):
    transport = ScriptedTransport(
        [
            b"OK\r>",
            b"4100BE3EB813\r>",
            b"Example\r>",
            code + b"\r>",
        ]
    )
    with pytest.raises(ElmProtocolError):
        await detect_protocol(ElmDriver(transport))
