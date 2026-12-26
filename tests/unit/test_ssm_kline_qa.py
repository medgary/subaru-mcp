import asyncio

import pytest
from ssm_policy_fixtures import scripted_policy

from subaru_mcp.elm.driver import ElmCommandRejected, ElmDriver, ElmProtocolError
from subaru_mcp.ssm.codec import SsmCodecError
from subaru_mcp.ssm.kline import SsmKlineTransport
from subaru_mcp.ssm.transport import SsmElmSession


class Wire:
    def __init__(self, replies: list[bytes]) -> None:
        self.replies = iter([b"OK\r>"] * 5 + replies)
        self.writes: list[bytes] = []
        self.closed = False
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
        self.closed = True


INIT = b"80F0100AFF3132334142434445016F\r>"


def make(replies: list[bytes], timeout: float = 2) -> tuple[SsmKlineTransport, Wire]:
    wire = Wire(replies)
    return SsmKlineTransport(
        SsmElmSession(ElmDriver(wire, timeout=timeout), policy=scripted_policy())
    ), wire


@pytest.mark.asyncio
async def test_concurrent_reads_and_cached_init() -> None:
    kline, wire = make([INIT, b"80F01002E8016B\r>", b"80F01002E8026C\r>"])
    first, second = await asyncio.gather(kline.initialize(), kline.initialize())
    assert first == second
    wire.block = True
    a = asyncio.create_task(kline.read_address(0xD9))
    await asyncio.wait_for(wire.entered.wait(), 1)
    b = asyncio.create_task(kline.read_address(0xD8))
    await asyncio.sleep(0)
    assert wire.writes[-1] == b"05A8000000D9\r"
    wire.release.set()
    assert await asyncio.gather(a, b) == [b"\xe8\x01", b"\xe8\x02"]
    assert wire.writes[5:] == [b"01BF\r", b"05A8000000D9\r", b"05A8000000D8\r"]
    await kline.close()


@pytest.mark.asyncio
async def test_waiting_cancellation() -> None:
    kline, wire = make([INIT, b"80F01002E8016B\r>"])
    await kline.initialize()
    wire.block = True
    a = asyncio.create_task(kline.read_address(0xD9))
    await asyncio.wait_for(wire.entered.wait(), 1)
    b = asyncio.create_task(kline.read_address(0xD8))
    await asyncio.sleep(0)
    b.cancel()
    with pytest.raises(asyncio.CancelledError):
        await b
    assert not wire.closed
    wire.release.set()
    assert await a == b"\xe8\x01"
    assert len(wire.writes) == 7
    await kline.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [False, True])
@pytest.mark.parametrize("during_init", [False, True])
async def test_interruption(cancel: bool, during_init: bool) -> None:
    kline, wire = make([INIT], timeout=0.1 if not cancel else 2)
    if not during_init:
        await kline.initialize()
    wire.block = True
    task = asyncio.create_task(
        kline.initialize() if during_init else kline.read_address(0xD9)
    )
    await asyncio.wait_for(wire.entered.wait(), 1)
    if cancel:
        task.cancel()
    with pytest.raises(asyncio.CancelledError if cancel else TimeoutError):
        await task
    assert wire.closed
    writes = wire.writes.copy()
    with pytest.raises(ElmProtocolError):
        await kline.initialize()
    with pytest.raises(ElmProtocolError):
        await kline.read_address(0xD9)
    assert wire.writes == writes


@pytest.mark.asyncio
@pytest.mark.parametrize("index", range(5))
async def test_configuration_failure(index: int) -> None:
    wire = Wire([])
    wire.replies = iter([b"OK\r>"] * index + [b"WRONG\r>"])
    session = SsmElmSession(ElmDriver(wire))
    with pytest.raises(ElmProtocolError):
        await session.configure_kline()
    assert wire.closed
    assert len(wire.writes) == index + 1
    with pytest.raises(ElmProtocolError):
        await session.configure_kline()
    assert len(wire.writes) == index + 1


@pytest.mark.asyncio
@pytest.mark.parametrize("can_first", [False, True])
async def test_mode_isolation(can_first: bool) -> None:
    wire = Wire([])
    session = SsmElmSession(ElmDriver(wire))
    first, second = (
        (session.configure_can, session.configure_kline)
        if can_first
        else (session.configure_kline, session.configure_can)
    )
    await first()
    await first()
    with pytest.raises(ElmProtocolError):
        await second()
    assert len(wire.writes) == 5
    assert not wire.closed
    await session.close()
    await session.close()
    assert wire.closed


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    [
        b"",
        b"80F01002E8036D\r80F01002E8036D\r>",
        b"8010F002E8036D\r>",
        b"80F01003E8036D\r>",
        b"80F01002E8036\r>",
        b"80F01002E8036D00\r>",
    ],
)
async def test_bad_frame(response: bytes) -> None:
    kline, wire = make([INIT, response])
    await kline.initialize()
    with pytest.raises(ElmProtocolError):
        await kline.read_address(0xD9)
    assert wire.closed


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "command", ["01BF", "05A8000000D9", "05B8000000D9", "04", "ATSH7E0", "ATBI\r04"]
)
async def test_kline_allowlist(command: str) -> None:
    wire = Wire([])
    driver = ElmDriver(wire)
    with pytest.raises(ElmCommandRejected):
        await driver.ssm_kline_config_command(command)
    assert not wire.writes


@pytest.mark.asyncio
@pytest.mark.parametrize("address", [-1, 0x1000000, True])
async def test_driver_invalid_address(address: int) -> None:
    wire = Wire([])
    with pytest.raises(SsmCodecError):
        await ElmDriver(wire).ssm_kline_read(address)
    assert not wire.writes


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "command", ["ATIB48", "ATBI", "ATSH8010F0", "01BF", "05A8000000D9"]
)
async def test_other_allowlists(command: str) -> None:
    wire = Wire([])
    driver = ElmDriver(wire)
    for method in (
        driver.command,
        driver.protocol_command,
        driver.obd_command,
        driver.ssm_config_command,
    ):
        with pytest.raises(ElmCommandRejected):
            await method(command)
    assert not wire.writes
