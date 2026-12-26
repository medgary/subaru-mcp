import asyncio

import pytest
from ssm_policy_fixtures import scripted_policy

from subaru_mcp.elm.driver import ElmDriver, ElmProtocolError, ElmResponseError
from subaru_mcp.elm.protocol import detect_protocol
from subaru_mcp.ssm.factory import create_ssm_transport
from subaru_mcp.ssm.transport import SsmElmSession


class Wire:
    def __init__(self, replies: list[bytes]) -> None:
        self.replies = iter(replies)
        self.writes: list[bytes] = []
        self.closes = 0
        self.fail_close = False
        self.block = False
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def write(self, data: bytes) -> None:
        self.writes.append(data)

    async def read(self, size: int) -> bytes:
        if self.block:
            self.entered.set()
            await self.release.wait()
        return next(self.replies, b"")

    async def close(self) -> None:
        self.closes += 1
        if self.fail_close:
            raise OSError("close failed")


def frame(body: bytes) -> bytes:
    raw = bytes([0x80, 0xF0, 0x10, len(body)]) + body
    return (raw + bytes([sum(raw) % 256])).hex().upper().encode() + b"\r>"


def replies(code: str) -> tuple[bytes, list[bytes]]:
    identity = bytes.fromhex(("EA" if code == "6" else "FF") + "313233414243444501")
    if code == "6":
        return identity, [b"00A\r0: EA3132334142\r1: 43444501\r>", b"E803\r>"]
    return identity, [frame(identity), frame(b"\xe8\x03")]


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["3", "4", "5", "6"])
async def test_detector_factory_lifecycle(code: str) -> None:
    identity, data = replies(code)
    wire = Wire(
        [b"OK\r>", b"410000000000\r>", b"Protocol\r>", b"A" + code.encode() + b"\r>"]
        + [b"OK\r>"] * 5
        + data
    )
    driver = ElmDriver(wire)
    detected = await detect_protocol(driver)
    transport = create_ssm_transport(driver, detected, policy=scripted_policy())
    assert len(wire.writes) == 4
    with pytest.raises(ElmProtocolError):
        await transport.read_address(0xD9)
    assert await asyncio.gather(transport.initialize(), transport.initialize()) == [
        identity,
        identity,
    ]
    assert await transport.read_address(0xD9) == b"\xe8\x03"
    assert len(wire.writes) == 11
    await transport.close()
    await transport.close()
    assert wire.closes == 1
    with pytest.raises(ElmProtocolError):
        await transport.initialize()
    with pytest.raises(ElmProtocolError):
        await driver.command("ATI")
    with pytest.raises(ElmProtocolError):
        SsmElmSession(driver)
    assert len(wire.writes) == 11


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["3", "6"])
async def test_waiting_and_active_cancellation(code: str) -> None:
    wire = Wire([])
    wire.block = True
    driver = ElmDriver(wire)
    transport = create_ssm_transport(driver, {"code": code})
    active = asyncio.create_task(transport.initialize())
    await asyncio.wait_for(wire.entered.wait(), 1)
    waiting = asyncio.create_task(transport.initialize())
    await asyncio.sleep(0)
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    assert wire.closes == 0
    with pytest.raises(ElmProtocolError):
        SsmElmSession(driver)
    active.cancel()
    with pytest.raises(asyncio.CancelledError):
        await active
    assert wire.closes >= 1
    with pytest.raises(ElmProtocolError):
        await transport.initialize()
    assert len(wire.writes) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["3", "6"])
async def test_explicit_close_failure(code: str) -> None:
    wire = Wire([])
    wire.fail_close = True
    driver = ElmDriver(wire)
    transport = create_ssm_transport(driver, {"code": code})
    with pytest.raises(OSError, match="close failed"):
        await transport.close()
    await transport.close()
    assert wire.closes == 1
    with pytest.raises(ElmProtocolError):
        await driver.command("ATI")
    with pytest.raises(ElmProtocolError):
        SsmElmSession(driver)


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["3", "6"])
async def test_primary_error_note(code: str) -> None:
    wire = Wire([b"NO DATA\r>"])
    wire.fail_close = True
    transport = create_ssm_transport(ElmDriver(wire), {"code": code})
    with pytest.raises(ElmResponseError) as error:
        await transport.initialize()
    assert any("close failed" in note for note in error.value.__notes__)
    assert wire.closes == 1


@pytest.mark.asyncio
async def test_claim_during_exchange() -> None:
    wire = Wire([b"ELM327\r>"])
    wire.block = True
    driver = ElmDriver(wire)
    task = asyncio.create_task(driver.command("ATI"))
    await asyncio.wait_for(wire.entered.wait(), 1)
    try:
        with pytest.raises(ElmProtocolError):
            SsmElmSession(driver)
    finally:
        wire.release.set()
        await task
    await SsmElmSession(driver).close()


@pytest.mark.asyncio
async def test_owned_driver_isolation() -> None:
    wire = Wire([])
    driver = ElmDriver(wire)
    session = SsmElmSession(driver)
    for exchange in (
        driver.command("ATI"),
        driver.protocol_command("ATSP0"),
        driver.obd_command("010C"),
        driver.ssm_config_command("ATSP6"),
        driver.ssm_kline_config_command("ATSP3"),
        driver.ssm_can_initialize(),
        driver.ssm_kline_initialize(),
        driver.ssm_can_read(0xD9),
        driver.ssm_kline_read(0xD9),
    ):
        with pytest.raises(ElmProtocolError):
            await exchange
    assert not wire.writes
    await session.close()
