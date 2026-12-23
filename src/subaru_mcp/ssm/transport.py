"""Read-only SSM transport contract and exclusive adapter session."""

import asyncio
from typing import Protocol

from subaru_mcp.elm.driver import ElmDriver, ElmProtocolError

_CAN_CONFIGURATION = ("ATSP6", "ATCAF1", "ATH0", "ATSH7E0", "ATCRA7E8")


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
        self._configured = False

    async def configure_can(self) -> None:
        async with self._lock:
            if self._closed:
                raise ElmProtocolError("SSM session is closed")
            if self._configured:
                return
            try:
                for command in _CAN_CONFIGURATION:
                    if await self.driver.ssm_config_command(command) != ("OK",):
                        raise ElmProtocolError("CAN configuration not acknowledged")
            except (Exception, asyncio.CancelledError):
                await self._close()
                raise
            self._configured = True

    async def _close(self) -> None:
        if not self._closed:
            self._closed = True
            await self.driver.transport.close()

    async def close(self) -> None:
        async with self._lock:
            await self._close()
