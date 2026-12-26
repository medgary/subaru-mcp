import pytest
from ssm_policy_fixtures import scripted_policy

from subaru_mcp.elm.driver import ElmDriver, ElmProtocolError, ElmResponseError
from subaru_mcp.ssm.can import SsmCanTransport
from subaru_mcp.ssm.codec import SsmCodecError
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


CONFIG = [b"ATSP6\r", b"ATCAF1\r", b"ATH0\r", b"ATSH7E0\r", b"ATCRA7E8\r"]
IDENTITY = bytes.fromhex("EA313233414243444501")
INIT = b"EA313233414243444501\r>"


def make_can(replies: list[bytes]) -> tuple[SsmCanTransport, ScriptedTransport]:
    wire = ScriptedTransport([b"OK\r>"] * 5 + replies)
    return SsmCanTransport(
        SsmElmSession(ElmDriver(wire), policy=scripted_policy())
    ), wire


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply", [INIT, b"00A\r0: EA 31 32 33 41 42\r1: 43 44 45 01\r>"]
)
async def test_initialize(reply: bytes) -> None:
    can, wire = make_can([reply])
    assert await can.initialize() == IDENTITY
    assert wire.writes == CONFIG + [b"AA\r"]
    assert not wire.closed


@pytest.mark.asyncio
@pytest.mark.parametrize("address", [0, 0xD9, 0xFFFFFF])
async def test_read(address: int) -> None:
    can, wire = make_can([INIT, b"E8 03\r>"])
    await can.initialize()
    assert await can.read_address(address) == b"\xe8\x03"
    assert wire.writes == CONFIG + [b"AA\r", f"A800{address:06X}\r".encode()]


@pytest.mark.asyncio
@pytest.mark.parametrize("address", [-1, 0x1000000, True])
async def test_invalid_address(address: int) -> None:
    can, wire = make_can([INIT])
    await can.initialize()
    with pytest.raises(SsmCodecError):
        await can.read_address(address)
    assert wire.writes == CONFIG + [b"AA\r"]
    assert not wire.closed


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply", [b"E8\r>", b"E80304\r>", b"EA03\r>", b"E8ZZ\r>", b"E803\rE803\r>"]
)
async def test_invalid_read(reply: bytes) -> None:
    can, wire = make_can([INIT, reply])
    await can.initialize()
    with pytest.raises(ElmProtocolError):
        await can.read_address(0xD9)
    assert wire.closed


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply",
    [
        b"EA31\r>",
        b"FF3132334142434445\r>",
        b"009\r1: EA3132334142\r0: 434445\r>",
        b"00A\r0: EA3132334142\r1: 434445\r>",
    ],
)
async def test_invalid_init(reply: bytes) -> None:
    can, wire = make_can([reply])
    with pytest.raises(ElmProtocolError):
        await can.initialize()
    assert wire.closed


@pytest.mark.asyncio
async def test_read_before_init() -> None:
    can, wire = make_can([])
    with pytest.raises(ElmProtocolError):
        await can.read_address(0xD9)
    assert not wire.writes


@pytest.mark.asyncio
async def test_adapter_error() -> None:
    can, wire = make_can([INIT, b"NO DATA\r>"])
    await can.initialize()
    with pytest.raises(ElmResponseError):
        await can.read_address(0xD9)
    assert wire.closed


@pytest.mark.asyncio
async def test_close() -> None:
    can, wire = make_can([])
    await can.close()
    await can.close()
    with pytest.raises(ElmProtocolError):
        await can.initialize()
    assert wire.closed
    assert not wire.writes
