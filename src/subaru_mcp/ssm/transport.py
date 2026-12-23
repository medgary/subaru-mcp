"""Read-only SSM transport contract and exclusive adapter session."""

import asyncio
from typing import Protocol

from subaru_mcp.elm.driver import ElmDriver, ElmProtocolError

_CAN_CONFIGURATION = ("ATSP6", "ATCAF1", "ATH0", "ATSH7E0", "ATCRA7E8")

_KLINE_CONFIGURATION = ("ATSP3", "ATIB48", "ATH1", "ATBI", "ATSH8010F0")


class SsmTransport(Protocol):
    async def initialize(self) -> bytes: ...

    async def read_address(self, address: int) -> bytes: ...

    async def close(self) -> None: ...


class SsmElmSession:
    """Exclusive adapter session; the caller must not share its driver."""

    def __init__(self, driver: ElmDriver) -> None:
        self.driver = driver
        self._lock = asyncio.Lock()
        self._closed = False
        self._configured: str | None = None

    async def configure_can(self) -> None:
        await self._configure("CAN")

    async def configure_kline(self) -> None:
        await self._configure("K-Line")

    async def _configure(self, mode: str) -> None:
        async with self._lock:
            if self._closed:
                raise ElmProtocolError("SSM session is closed")
            if self._configured == mode:
                return
            if self._configured is not None:
                raise ElmProtocolError(
                    "SSM session already configured for another mode"
                )
            commands = _CAN_CONFIGURATION if mode == "CAN" else _KLINE_CONFIGURATION
            exchange = (
                self.driver.ssm_config_command
                if mode == "CAN"
                else self.driver.ssm_kline_config_command
            )
            try:
                for command in commands:
                    if await exchange(command) != ("OK",):
                        raise ElmProtocolError(f"{mode} configuration not acknowledged")
            except (Exception, asyncio.CancelledError):
                await self._close()
                raise
            self._configured = mode

    async def _close(self) -> None:
        if not self._closed:
            self._closed = True
            await self.driver.transport.close()

    async def close(self) -> None:
        async with self._lock:
            await self._close()
