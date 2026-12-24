import pytest

from subaru_mcp.elm.driver import ElmDriver, ElmProtocolError, ElmResponseError
from subaru_mcp.ssm.can import SsmCanTransport
from subaru_mcp.ssm.factory import create_ssm_transport
from subaru_mcp.ssm.kline import SsmKlineTransport
from subaru_mcp.ssm.transport import SsmElmSession


class Wire:
    def __init__(self, replies: list[bytes] | None = None) -> None:
        self.replies = iter(replies or [])
        self.writes: list[bytes] = []
        self.fail_close = False

    async def write(self, data: bytes) -> None:
        self.writes.append(data)

    async def read(self, size: int) -> bytes:
        return next(self.replies, b"")

    async def close(self) -> None:
        if self.fail_close:
            raise OSError("close failed")


@pytest.mark.parametrize("code", ["3", "4", "5", "6"])
def test_factory(code: str) -> None:
    wire = Wire()
    family = "CAN" if code == "6" else "K-Line"
    transport = create_ssm_transport(ElmDriver(wire), {"code": code, "family": family})
    assert isinstance(transport, SsmCanTransport if code == "6" else SsmKlineTransport)
    assert not wire.writes


@pytest.mark.parametrize(
    "code", ["0", "1", "2", "7", "8", "9", "A", "B", "C", "", True]
)
def test_unsupported(code: str | bool) -> None:
    wire = Wire()
    with pytest.raises(ElmProtocolError):
        create_ssm_transport(ElmDriver(wire), {"code": code})
    assert not wire.writes


def test_inconsistent_detection() -> None:
    with pytest.raises(ElmProtocolError):
        create_ssm_transport(ElmDriver(Wire()), {"code": "6", "family": "K-Line"})


def test_exclusive_session() -> None:
    driver = ElmDriver(Wire())
    SsmElmSession(driver)
    with pytest.raises(ElmProtocolError):
        SsmElmSession(driver)


@pytest.mark.asyncio
async def test_owned_driver_blocks_obd() -> None:
    wire = Wire()
    driver = ElmDriver(wire)
    SsmElmSession(driver)
    with pytest.raises(ElmProtocolError):
        await driver.obd_command("010C")
    assert not wire.writes


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["CAN", "K-Line"])
async def test_cleanup_preserves_primary_error(mode: str) -> None:
    wire = Wire([b"NO DATA\r>"])
    wire.fail_close = True
    session = SsmElmSession(ElmDriver(wire))
    configure = session.configure_can if mode == "CAN" else session.configure_kline
    with pytest.raises(ElmResponseError):
        await configure()
    with pytest.raises(ElmProtocolError):
        await configure()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply",
    [b"009\r0: EA31\r1: 32334142434445\r>", b"009\r0: EA31323341424344\r1: 45\r>"],
)
async def test_caf1_frame_lengths(reply: bytes) -> None:
    wire = Wire([b"OK\r>"] * 5 + [reply])
    transport = SsmCanTransport(SsmElmSession(ElmDriver(wire)))
    with pytest.raises(ElmProtocolError):
        await transport.initialize()
