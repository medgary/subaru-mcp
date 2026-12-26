import asyncio
import math

from subaru_mcp.exceptions import (
    TransportDisconnected,
    TransportError,
    TransportTimeout,
)


class TcpTransport:
    """Sequential, single-owner TCP byte stream; no protocol framing."""

    def __init__(self, host: str, port: int, *, timeout: float = 1.0) -> None:
        if not host.strip():
            raise ValueError("host must not be empty")
        if not 1 <= port <= 65535:
            raise ValueError("port must be between 1 and 65535")
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be finite and positive")
        self.host = host
        self.port = port
        self.timeout = timeout
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._generation = 0

    @property
    def connection_generation(self) -> int:
        return self._generation

    @property
    def connected(self) -> bool:
        return self._writer is not None and not self._writer.is_closing()

    async def connect(self) -> None:
        if self.connected:
            return
        await self.close()
        try:
            async with asyncio.timeout(self.timeout):
                self._reader, self._writer = await asyncio.open_connection(
                    self.host, self.port
                )
                self._generation += 1
        except TimeoutError as exc:
            raise TransportTimeout("TCP connect timed out") from exc
        except OSError as exc:
            raise TransportError("TCP connect failed") from exc

    async def write(self, data: bytes) -> None:
        writer = self._writer
        if writer is None or not self.connected:
            raise TransportDisconnected("TCP is not connected")
        try:
            async with asyncio.timeout(self.timeout):
                writer.write(data)
                await writer.drain()
        except asyncio.CancelledError:
            await self.close()
            raise
        except TimeoutError as exc:
            await self.close()
            raise TransportTimeout("TCP write timed out") from exc
        except OSError as exc:
            await self.close()
            raise TransportError("TCP write failed") from exc

    async def read(self, max_bytes: int = 4096) -> bytes:
        if max_bytes <= 0:
            raise ValueError("max_bytes must be positive")
        reader = self._reader
        if reader is None or not self.connected:
            raise TransportDisconnected("TCP is not connected")
        try:
            async with asyncio.timeout(self.timeout):
                data = await reader.read(max_bytes)
        except asyncio.CancelledError:
            await self.close()
            raise
        except TimeoutError as exc:
            await self.close()
            raise TransportTimeout("TCP read timed out") from exc
        except OSError as exc:
            await self.close()
            raise TransportError("TCP read failed") from exc
        if not data:
            await self.close()
            raise TransportDisconnected("TCP peer closed the stream")
        return data

    async def close(self) -> None:
        writer = self._writer
        self._reader = None
        self._writer = None
        if writer is None:
            return
        self._generation += 1
        writer.close()
        try:
            async with asyncio.timeout(self.timeout):
                await writer.wait_closed()
        except (TimeoutError, OSError):
            writer.transport.abort()
        except asyncio.CancelledError:
            writer.transport.abort()
            raise
