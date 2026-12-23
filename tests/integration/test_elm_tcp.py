import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest

from subaru_mcp.elm.driver import (
    ElmCommandRejected,
    ElmDriver,
    ElmProtocolError,
    ElmResponseError,
)
from subaru_mcp.exceptions import TransportDisconnected
from subaru_mcp.transport.tcp import TcpTransport


class Simulator:
    """Loopback-only adapter simulator with deterministic fault injection."""

    def __init__(self, mode: str = "normal") -> None:
        self.mode = mode
        self.commands: list[bytes] = []
        self.received = asyncio.Event()
        self.release = asyncio.Event()
        self.tasks: set[asyncio.Task[None]] = set()

    async def handle(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        task = asyncio.current_task()
        assert task is not None
        self.tasks.add(task)
        echo = True
        try:
            while True:
                command = (await reader.readuntil(b"\r"))[:-1]
                self.commands.append(command)
                self.received.set()
                if self.mode == "eof":
                    return
                if self.mode == "hold":
                    await self.release.wait()
                if self.mode == "slow":
                    for _ in range(20):
                        writer.write(b"A")
                        await writer.drain()
                        await asyncio.sleep(0.02)
                    continue
                if self.mode == "error" and len(self.commands) == 1:
                    response = b"NO DATA"
                elif self.mode == "searching":
                    response = b"SEARCHING...\rELM327 v1.5"
                elif self.mode == "boundary":
                    response = b"123456"
                elif command == b"ATI":
                    response = b"ELM327 v1.5"
                else:
                    response = b"OK"
                prefix = command + b"\r" if echo else b""
                if command == b"ATE0":
                    echo = False
                writer.write(prefix + response + b"\r")
                await writer.drain()
                await asyncio.sleep(0.001)
                writer.write(b">")
                await writer.drain()
        except (asyncio.IncompleteReadError, OSError):
            pass
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass
            self.tasks.discard(task)


@asynccontextmanager
async def session(
    mode: str = "normal",
) -> AsyncIterator[tuple[Simulator, TcpTransport]]:
    sim = Simulator(mode)
    server = await asyncio.start_server(sim.handle, "127.0.0.1", 0)
    async with server:
        port = server.sockets[0].getsockname()[1]
        transport = TcpTransport("127.0.0.1", port)
        await transport.connect()
        try:
            yield sim, transport
        finally:
            await transport.close()
            tasks = list(sim.tasks)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.asyncio
async def test_initialization_and_echo() -> None:
    async with session() as (sim, transport):
        driver = ElmDriver(transport)
        assert await driver.command("ATI") == ("ELM327 v1.5",)
        for command in ("ATE0", "ATL0", "ATS0"):
            assert await driver.command(command) == ("OK",)
        assert await driver.command("ATI") == ("ELM327 v1.5",)
        assert sim.commands == [b"ATI", b"ATE0", b"ATL0", b"ATS0", b"ATI"]


@pytest.mark.asyncio
async def test_cancel_active() -> None:
    async with session("hold") as (sim, transport):
        task = asyncio.create_task(ElmDriver(transport).command("ATI"))
        await asyncio.wait_for(sim.received.wait(), 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not transport.connected


@pytest.mark.asyncio
async def test_cancel_waiting() -> None:
    async with session("hold") as (sim, transport):
        driver = ElmDriver(transport)
        active = asyncio.create_task(driver.command("ATI"))
        await asyncio.wait_for(sim.received.wait(), 1)
        waiting = asyncio.create_task(driver.command("ATE0"))
        await asyncio.sleep(0)
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        sim.release.set()
        assert await active == ("ELM327 v1.5",)
        assert transport.connected
        assert sim.commands == [b"ATI"]


@pytest.mark.asyncio
async def test_total_deadline() -> None:
    async with session("slow") as (_, transport):
        with pytest.raises(TimeoutError):
            await ElmDriver(transport, timeout=0.1).command("ATI")
        assert not transport.connected


@pytest.mark.asyncio
async def test_error_recovery() -> None:
    async with session("error") as (_, transport):
        driver = ElmDriver(transport)
        with pytest.raises(ElmResponseError):
            await driver.command("ATI")
        assert transport.connected
        assert await driver.command("ATI") == ("ELM327 v1.5",)


@pytest.mark.asyncio
async def test_eof() -> None:
    async with session("eof") as (_, transport):
        with pytest.raises(TransportDisconnected):
            await ElmDriver(transport).command("ATI")
        assert not transport.connected


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [11, 12])
async def test_boundary(limit: int) -> None:
    async with session("boundary") as (_, transport):
        driver = ElmDriver(transport, max_response=limit)
        if limit == 12:
            assert await driver.command("ATI") == ("123456",)
        else:
            with pytest.raises(ElmProtocolError):
                await driver.command("ATI")
            assert not transport.connected


@pytest.mark.asyncio
async def test_forbidden_never_sent() -> None:
    async with session() as (sim, transport):
        driver = ElmDriver(transport)
        with pytest.raises(ElmCommandRejected):
            await driver.command("ATI\r04")
        assert await driver.command("ATI") == ("ELM327 v1.5",)
        assert sim.commands == [b"ATI"]


@pytest.mark.parametrize("timeout", [0, -1, float("inf"), float("nan")])
def test_invalid_timeout(timeout: float) -> None:
    with pytest.raises(ValueError):
        ElmDriver(TcpTransport("127.0.0.1", 1), timeout=timeout)


@pytest.mark.parametrize("limit", [0, -1])
def test_invalid_limit(limit: int) -> None:
    with pytest.raises(ValueError):
        ElmDriver(TcpTransport("127.0.0.1", 1), max_response=limit)


@pytest.mark.asyncio
async def test_searching_status() -> None:
    async with session("searching") as (_, transport):
        assert await ElmDriver(transport).command("ATI") == ("ELM327 v1.5",)
