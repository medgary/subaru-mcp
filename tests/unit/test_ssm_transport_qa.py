import asyncio

import pytest

from subaru_mcp.elm.driver import (
    ElmCommandRejected,
    ElmDriver,
    ElmProtocolError,
    ElmResponseError,
)
from subaru_mcp.ssm.transport import SsmElmSession


class FakeTransport:
    def __init__(self, reply: bytes = b"OK\r>", *, block: bool = False) -> None:
        self.reply = reply
        self.block = block
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.writes: list[bytes] = []
        self.closes = 0

    async def write(self, data: bytes) -> None:
        self.writes.append(data)

    async def read(self, size: int) -> bytes:
        self.entered.set()
        if self.block:
            await self.release.wait()
        return self.reply

    async def close(self) -> None:
        self.closes += 1


@pytest.mark.asyncio
async def test_concurrent_configuration() -> None:
    transport = FakeTransport(block=True)
    session = SsmElmSession(ElmDriver(transport))
    first = asyncio.create_task(session.configure_can())
    await transport.entered.wait()
    second = asyncio.create_task(session.configure_can())
    transport.release.set()
    await asyncio.gather(first, second)
    await session.configure_can()
    assert len(transport.writes) == 5
    await asyncio.gather(session.close(), session.close())
    assert transport.closes == 1
    with pytest.raises(ElmProtocolError):
        await session.configure_can()


@pytest.mark.asyncio
async def test_waiting_cancellation() -> None:
    transport = FakeTransport(block=True)
    session = SsmElmSession(ElmDriver(transport))
    first = asyncio.create_task(session.configure_can())
    await transport.entered.wait()
    second = asyncio.create_task(session.configure_can())
    await asyncio.sleep(0)
    second.cancel()
    with pytest.raises(asyncio.CancelledError):
        await second
    assert transport.closes == 0
    transport.release.set()
    await first
    assert len(transport.writes) == 5
    await session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [False, True])
async def test_interrupted_configuration(cancel: bool) -> None:
    transport = FakeTransport(block=True)
    session = SsmElmSession(ElmDriver(transport, timeout=1 if cancel else 0.02))
    task = asyncio.create_task(session.configure_can())
    await transport.entered.wait()
    if cancel:
        task.cancel()
    with pytest.raises(asyncio.CancelledError if cancel else TimeoutError):
        await task
    assert transport.closes >= 1
    assert len(transport.writes) == 1
    with pytest.raises(ElmProtocolError):
        await session.configure_can()


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", [b"?\r>", b"NO DATA\r>", b"STOPPED\r>"])
async def test_adapter_error(reply: bytes) -> None:
    transport = FakeTransport(reply)
    session = SsmElmSession(ElmDriver(transport))
    with pytest.raises(ElmResponseError):
        await session.configure_can()
    assert transport.closes == 1
    assert len(transport.writes) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "command",
    ["AA", "A8000000D9", "04", "ATSP0", "ATI", "ATSP6\r04", "atsp6", "", "ATSH7E1"],
)
async def test_configuration_allowlist(command: str) -> None:
    transport = FakeTransport()
    with pytest.raises(ElmCommandRejected):
        await ElmDriver(transport).ssm_config_command(command)
    assert not transport.writes


@pytest.mark.asyncio
async def test_close_waits_for_configuration() -> None:
    transport = FakeTransport(block=True)
    session = SsmElmSession(ElmDriver(transport))
    first = asyncio.create_task(session.configure_can())
    await transport.entered.wait()
    closing = asyncio.create_task(session.close())
    await asyncio.sleep(0)
    assert not closing.done()
    transport.release.set()
    await asyncio.gather(first, closing)
    assert len(transport.writes) == 5
    assert transport.closes == 1
