"""Single-client loopback TCP simulator."""

import asyncio
from contextlib import suppress

from subaru_mcp.simulator.elm import VirtualElm
from subaru_mcp.simulator.faults import Fault, FaultInjectionEngine, FaultKind


class SimulatorServer:
    def __init__(
        self,
        adapter: VirtualElm,
        *,
        port: int = 0,
        faults: FaultInjectionEngine | None = None,
    ) -> None:
        if type(port) is not int or not 0 <= port <= 65535:
            raise ValueError("Invalid port")
        self._adapter = adapter
        self._faults = faults
        self._requested_port = port
        self._server: asyncio.Server | None = None
        self._client: asyncio.StreamWriter | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._commands: list[str] = []
        self._lock = asyncio.Lock()

    @property
    def port(self) -> int:
        if self._server is None or not self._server.sockets:
            raise RuntimeError("Server not started")
        return int(self._server.sockets[0].getsockname()[1])

    @property
    def commands(self) -> tuple[str, ...]:
        return tuple(self._commands)

    async def start(self) -> None:
        async with self._lock:
            if self._server is None:
                self._server = await asyncio.start_server(
                    self._accept, "127.0.0.1", self._requested_port, limit=4096
                )

    def _accept(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        if self._client is not None or self._server is None:
            writer.close()
            return
        self._client = writer
        task = asyncio.create_task(self._serve(reader, writer))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _serve(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            while True:
                raw = await reader.readuntil(b"\r")
                command = raw[:-1].decode("ascii")
                self._commands.append(command)
                fault = (
                    self._faults.next_fault()
                    if self._faults is not None
                    else Fault(FaultKind.NORMAL)
                )
                response = self._adapter.exchange(command)
                if fault.kind is FaultKind.DISCONNECT:
                    return
                await self._send_response(writer, response, fault)
        except (
            OSError,
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
            UnicodeError,
        ):
            pass
        finally:
            writer.close()
            with suppress(OSError):
                await asyncio.shield(writer.wait_closed())
            if self._client is writer:
                self._client = None

    async def _send_response(
        self, writer: asyncio.StreamWriter, response: bytes, fault: Fault
    ) -> None:
        if fault.kind is FaultKind.NO_RESPONSE:
            return
        if fault.kind is FaultKind.DELAY:
            await asyncio.sleep(fault.delay)
        elif fault.kind is FaultKind.CORRUPTION:
            response = b"\xff" + response[1:]
        elif fault.kind is FaultKind.TRUNCATION:
            response = response[:-1][: fault.size]
        elif fault.kind is FaultKind.FRAGMENTATION:
            for offset in range(0, len(response), fault.size):
                writer.write(response[offset : offset + fault.size])
                await writer.drain()
                await asyncio.sleep(0)
            return
        writer.write(response)
        await writer.drain()

    async def close(self) -> None:
        async with self._lock:
            server = self._server
            self._server = None
            if server is not None:
                server.close()
            client = self._client
            if client is not None:
                client.close()
            tasks = tuple(self._tasks)
            for task in tasks:
                task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            if client is not None:
                with suppress(OSError):
                    await client.wait_closed()
            self._client = None
            if server is not None:
                await server.wait_closed()
