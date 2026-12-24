import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest

from subaru_mcp.elm.driver import ElmCommandRejected, ElmDriver, ElmResponseError
from subaru_mcp.obd.client import ObdClient
from subaru_mcp.transport.tcp import TcpTransport


@asynccontextmanager
async def session(
    replies: list[bytes | None],
) -> AsyncIterator[tuple[ElmDriver, list[bytes], asyncio.Event]]:
    commands: list[bytes] = []
    received = asyncio.Event()
    finished = asyncio.Event()

    async def handle(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            for reply in replies:
                commands.append(await reader.readuntil(b"\r"))
                received.set()
                if reply is None:
                    await reader.read()
                    return
                writer.write(reply[:-1])
                await writer.drain()
                await asyncio.sleep(0.005)
                writer.write(reply[-1:])
                await writer.drain()
            await reader.read()
        except (OSError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass
            finished.set()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    async with server:
        transport = TcpTransport("127.0.0.1", server.sockets[0].getsockname()[1])
        await transport.connect()
        try:
            yield ElmDriver(transport), commands, received
        finally:
            await transport.close()
            await asyncio.wait_for(finished.wait(), 2)


@pytest.mark.asyncio
async def test_parallel_fragmented() -> None:
    async with session([b"410C1F40\r>", b"410564\r>"]) as (driver, commands, _):
        client = ObdClient(driver)
        rpm, temp = await asyncio.gather(client.read(12), client.read(5))
        assert (rpm.value, temp.value) == (2000, 60)
        assert rpm.raw == ("410C1F40",)
        assert commands == [b"010C\r", b"0105\r"]


@pytest.mark.asyncio
async def test_recovery() -> None:
    async with session([b"NO DATA\r>", b"410C1F40\r>"]) as (driver, commands, _):
        client = ObdClient(driver)
        with pytest.raises(ElmResponseError):
            await client.read(12)
        assert (await client.read(12)).value == 2000
        assert commands == [b"010C\r", b"010C\r"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "command", ["04", "08", "ATSH7E0", "0140", "010C\r04", "ATI", "ATSP0", "", "010c"]
)
async def test_allowlist(command: str) -> None:
    async with session([b"410C1F40\r>"]) as (driver, commands, _):
        with pytest.raises(ElmCommandRejected):
            await driver.obd_command(command)
        assert (await ObdClient(driver).read(12)).value == 2000
        assert commands == [b"010C\r"]


@pytest.mark.asyncio
async def test_isolation() -> None:
    async with session([b"410C1F40\r>"]) as (driver, commands, _):
        for method in (driver.command, driver.protocol_command):
            with pytest.raises(ElmCommandRejected):
                await method("010C")
        await ObdClient(driver).read(12)
        assert commands == [b"010C\r"]


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [False, True])
async def test_interrupted(cancel: bool) -> None:
    async with session([None]) as (driver, commands, received):
        driver.timeout = 0.2 if not cancel else 2
        task = asyncio.create_task(ObdClient(driver).read(12))
        await asyncio.wait_for(received.wait(), 1)
        if cancel:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            with pytest.raises(TimeoutError):
                await task
        assert commands == [b"010C\r"]
        assert not driver.transport.connected
