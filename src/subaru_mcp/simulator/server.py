"""Single-client loopback TCP simulator."""

import asyncio
from contextlib import suppress

from subaru_mcp.simulator.elm import VirtualElm


class SimulatorServer:
    def __init__(self, adapter: VirtualElm, *, port: int = 0) -> None:
        if type(port) is not int or not 0 <= port <= 65535:
            raise ValueError("Invalid port")
        self._adapter = adapter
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
        task = asyncio.create_task(self._serve(reader, writer))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _serve(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            if self._client is not None or self._server is None:
                return
            self._client = writer
            while True:
                raw = await reader.readuntil(b"\r")
                command = raw[:-1].decode("ascii")
                self._commands.append(command)
                writer.write(self._adapter.exchange(command))
                await writer.drain()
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
                await writer.wait_closed()
            if self._client is writer:
                self._client = None

    async def close(self) -> None:
        async with self._lock:
            if self._server is not None:
                self._server.close()
                if self._client is not None:
                    self._client.close()
                await self._server.wait_closed()
                self._server = None
            if self._tasks:
                await asyncio.gather(*tuple(self._tasks))
