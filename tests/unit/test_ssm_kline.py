import pytest
from ssm_policy_fixtures import scripted_policy

from subaru_mcp.elm.driver import ElmDriver, ElmProtocolError, ElmResponseError
from subaru_mcp.ssm.codec import SsmCodecError
from subaru_mcp.ssm.kline import SsmKlineTransport
from subaru_mcp.ssm.transport import SsmElmSession


class ScriptedTransport:
    def __init__(self, replies: list[bytes]) -> None:
        self.replies = iter(replies)
        self.writes: list[bytes] = []
        self.closed = False

    async def write(self, data: bytes) -> None:
        self.writes.append(data)

    async def read(self, size: int) -> bytes:
        return next(self.replies, b"")

    async def close(self) -> None:
        self.closed = True


CONFIG = [b"ATSP3\r", b"ATIB48\r", b"ATH1\r", b"ATBI\r", b"ATSH8010F0\r"]
IDENTITY = bytes.fromhex("FF313233414243444501")


def frame(body: bytes) -> bytes:
    data = b"\x80\xf0\x10" + bytes([len(body)]) + body
    return data + bytes([sum(data) & 255])


def reply(body: bytes) -> bytes:
    return frame(body).hex().upper().encode() + b"\r>"


INIT = reply(IDENTITY)


def make_kline(replies: list[bytes]) -> tuple[SsmKlineTransport, ScriptedTransport]:
    wire = ScriptedTransport([b"OK\r>"] * 5 + replies)
    return SsmKlineTransport(
        SsmElmSession(ElmDriver(wire), policy=scripted_policy())
    ), wire


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply", [INIT, frame(IDENTITY).hex(" ").upper().encode() + b"\r>"]
)
async def test_initialize(reply: bytes) -> None:
    kline, wire = make_kline([reply])
    assert await kline.initialize() == IDENTITY
    assert wire.writes == CONFIG + [b"01BF\r"]
    assert not wire.closed


@pytest.mark.asyncio
@pytest.mark.parametrize("address", [0, 0xD9, 0xFFFFFF])
async def test_read(address: int) -> None:
    kline, wire = make_kline([INIT, reply(b"\xe8\x03")])
    await kline.initialize()
    assert await kline.read_address(address) == b"\xe8\x03"
    assert wire.writes == CONFIG + [b"01BF\r", f"05A800{address:06X}\r".encode()]


@pytest.mark.asyncio
@pytest.mark.parametrize("address", [-1, 0x1000000, True])
async def test_invalid_address(address: int) -> None:
    kline, wire = make_kline([INIT])
    await kline.initialize()
    with pytest.raises(SsmCodecError):
        await kline.read_address(address)
    assert wire.writes == CONFIG + [b"01BF\r"]
    assert not wire.closed


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply",
    [
        reply(b"\xe8"),
        reply(b"\xe8\x03\x04"),
        reply(b"\xea\x03"),
        b"80F01002E8ZZ6D\r>",
        b"80F01002E80300\r>",
    ],
)
async def test_invalid_read(reply: bytes) -> None:
    kline, wire = make_kline([INIT, reply])
    await kline.initialize()
    with pytest.raises(ElmProtocolError):
        await kline.read_address(0xD9)
    assert wire.closed


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply",
    [
        reply(b"\xff1"),
        reply(b"\xea123ABCDE"),
        b"8010F009FF313233414243444500\r>",
        INIT[:-4] + b"\r>",
    ],
)
async def test_invalid_init(reply: bytes) -> None:
    kline, wire = make_kline([reply])
    with pytest.raises(ElmProtocolError):
        await kline.initialize()
    assert wire.closed


@pytest.mark.asyncio
async def test_read_before_init() -> None:
    kline, wire = make_kline([])
    with pytest.raises(ElmProtocolError):
        await kline.read_address(0xD9)
    assert not wire.writes


@pytest.mark.asyncio
async def test_adapter_error() -> None:
    kline, wire = make_kline([INIT, b"NO DATA\r>"])
    await kline.initialize()
    with pytest.raises(ElmResponseError):
        await kline.read_address(0xD9)
    assert wire.closed


@pytest.mark.asyncio
async def test_close() -> None:
    kline, wire = make_kline([])
    await kline.close()
    await kline.close()
    with pytest.raises(ElmProtocolError):
        await kline.initialize()
    assert wire.closed
    assert not wire.writes
