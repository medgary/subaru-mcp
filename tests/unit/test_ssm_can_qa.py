import asyncio

import pytest
from ssm_policy_fixtures import scripted_policy

from subaru_mcp.elm.driver import ElmCommandRejected, ElmDriver, ElmProtocolError
from subaru_mcp.ssm.can import SsmCanTransport
from subaru_mcp.ssm.codec import SsmCodecError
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


INIT = b"EA313233414243444501\r>"


def make(replies: list[bytes], timeout: float = 2) -> tuple[SsmCanTransport, Wire]:
    wire = Wire(replies)
    return SsmCanTransport(
        SsmElmSession(ElmDriver(wire, timeout=timeout), policy=scripted_policy())
    ), wire


@pytest.mark.asyncio
async def test_concurrent_reads_and_cached_init() -> None:
    can, wire = make([INIT, b"E801\r>", b"E802\r>"])
    first, second = await asyncio.gather(can.initialize(), can.initialize())
    assert first == second
    wire.block = True
    a = asyncio.create_task(can.read_address(0xD9))
    await asyncio.wait_for(wire.entered.wait(), 1)
    b = asyncio.create_task(can.read_address(0xD8))
    await asyncio.sleep(0)
    assert wire.writes[-1] == b"A8000000D9\r"
    wire.release.set()
    assert await asyncio.gather(a, b) == [b"\xe8\x01", b"\xe8\x02"]
    assert wire.writes[5:] == [b"AA\r", b"A8000000D9\r", b"A8000000D8\r"]
    await can.close()


@pytest.mark.asyncio
async def test_waiting_cancellation() -> None:
    can, wire = make([INIT, b"E801\r>"])
    await can.initialize()
    wire.block = True
    a = asyncio.create_task(can.read_address(0xD9))
    await asyncio.wait_for(wire.entered.wait(), 1)
    b = asyncio.create_task(can.read_address(0xD8))
    await asyncio.sleep(0)
    b.cancel()
    with pytest.raises(asyncio.CancelledError):
        await b
    assert not wire.closed
    wire.release.set()
    assert await a == b"\xe8\x01"
    assert len(wire.writes) == 7
    await can.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [False, True])
@pytest.mark.parametrize("during_init", [False, True])
async def test_interruption(cancel: bool, during_init: bool) -> None:
    can, wire = make([INIT], timeout=0.1 if not cancel else 2)
    if not during_init:
        await can.initialize()
    wire.block = True
    task = asyncio.create_task(
        can.initialize() if during_init else can.read_address(0xD9)
    )
    await asyncio.wait_for(wire.entered.wait(), 1)
    if cancel:
        task.cancel()
    with pytest.raises(asyncio.CancelledError if cancel else TimeoutError):
        await task
    assert wire.closed
    writes = wire.writes.copy()
    with pytest.raises(ElmProtocolError):
        await can.initialize()
    with pytest.raises(ElmProtocolError):
        await can.read_address(0xD9)
    assert wire.writes == writes


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply",
    [
        b"",
        b"009\r0: EA3132334142\r0: 434445\r>",
        b"009\r0: EA3132334142\r2: 434445\r>",
        b"009\r0: EA3132334142\r1: 43444\r>",
        b"000\r0: EA3132334142434445\r>",
        b"009\r0: EA3132334142\r1: 434445\r2: FF\r>",
    ],
)
async def test_bad_multiline(reply: bytes) -> None:
    can, wire = make([reply])
    with pytest.raises(ElmProtocolError):
        await can.initialize()
    assert wire.closed


@pytest.mark.asyncio
@pytest.mark.parametrize("remaining", range(1, 8))
async def test_caf1_zero_padding_preserves_declared_bytes(remaining: int) -> None:
    tail = bytes(range(1, remaining)) + b"\x00"
    body = bytes.fromhex("EA313233414243444501020304") + tail
    reply = (
        f"{len(body):03X}\r0:EA3132334142\r1:43444501020304\r"
        f"2:{tail.ljust(7, bytes(1)).hex()}\r>"
    )
    can, wire = make([reply.encode()])
    assert await can.initialize() == body
    assert wire.writes.count(b"AA\r") == 1
    await can.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "last",
    [
        b"43444500",  # partial padding
        b"43444501000000",  # first excess byte nonzero
        b"43444500000001",  # last excess byte nonzero
        b"4344450000000000",  # over seven bytes
        b"434445\r2:00000000000000",  # extra continuation
        b"43444500000000\r2:00000000000000",  # padding before another line
        b"4344",  # truncated payload
    ],
)
async def test_caf1_invalid_padding_closes_without_retry(last: bytes) -> None:
    can, wire = make([b"009\r0:EA3132334142\r1:" + last + b"\r>"])
    with pytest.raises(ElmProtocolError):
        await can.initialize()
    assert wire.closed
    assert wire.writes.count(b"AA\r") == 1


@pytest.mark.asyncio
async def test_sequence_wrap() -> None:
    body = bytes.fromhex("EA3132334142434445") + bytes(range(110))
    chunks = [body[:6]] + [body[i : i + 7] for i in range(6, len(body), 7)]
    reply = (
        f"{len(body):03X}\r"
        + "".join(f"{i % 16:X}: {chunk.hex()}\r" for i, chunk in enumerate(chunks))
        + ">"
    )
    can, _ = make([reply.encode()])
    assert await can.initialize() == body
    await can.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["AA", "A8000000D9", "B8000000D900", "04"])
async def test_allowlist_isolation(command: str) -> None:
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


@pytest.mark.asyncio
@pytest.mark.parametrize("address", [-1, 0x1000000, True])
async def test_driver_invalid_address(address: int) -> None:
    wire = Wire([])
    with pytest.raises(SsmCodecError):
        await ElmDriver(wire).ssm_can_read(address)
    assert not wire.writes
