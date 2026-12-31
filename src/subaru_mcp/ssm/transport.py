"""Read-only SSM transport contract and exclusive adapter session."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Protocol

from subaru_mcp.elm.driver import ElmDriver, ElmProtocolError
from subaru_mcp.ssm.codec import EcuIdentity
from subaru_mcp.ssm.group import SsmGroupReadPolicy
from subaru_mcp.ssm.policy import SsmReadPolicy

_CAN_CONFIGURATION = ("ATSP6", "ATCAF1", "ATH0", "ATSH7E0", "ATCRA7E8")

_KLINE_CONFIGURATION = ("ATSP3", "ATIB48", "ATH1", "ATBI", "ATSH8010F0")


class SsmTransport(Protocol):
    @property
    def read_policy(self) -> SsmReadPolicy | None: ...

    async def initialize(self) -> bytes: ...

    async def read_address(self, address: int) -> bytes: ...

    async def close(self) -> None: ...


class SsmElmSession:
    """Exclusive adapter session; the caller must not share its driver."""

    def __init__(
        self,
        driver: ElmDriver,
        *,
        policy: SsmReadPolicy | None = None,
        group_policy: SsmGroupReadPolicy | None = None,
    ) -> None:
        if policy is not None and not isinstance(policy, SsmReadPolicy):
            raise TypeError("Invalid SSM read policy")
        if group_policy is not None and not isinstance(
            group_policy, SsmGroupReadPolicy
        ):
            raise TypeError("Invalid SSM group read policy")
        if group_policy is not None and policy is None:
            policy = group_policy.read_policy
        elif group_policy is not None and policy is not group_policy.read_policy:
            raise TypeError("Group policy belongs to another read policy")
        self._policy = policy
        self._group_policy = group_policy
        self._owner = object()
        driver._claim(self._owner)
        self.driver = driver
        self._lock = asyncio.Lock()
        self._closed = False
        self._configured: str | None = None

    @property
    def read_policy(self) -> SsmReadPolicy | None:
        return self._policy

    @property
    def group_policy(self) -> SsmGroupReadPolicy | None:
        return self._group_policy

    def permits_group(self, identity: EcuIdentity, addresses: tuple[int, ...]) -> bool:
        """Group rights never follow from single-address rights."""
        if self._group_policy is None:
            return False
        return self._group_policy.permits(identity, addresses)

    def _bind_reads(self, identity: EcuIdentity) -> None:
        if self._closed or self._configured is None:
            raise ElmProtocolError("Inactive SSM session")
        permitted = self._policy.resolve(identity) if self._policy else ()
        self.driver._bind_ssm_reads(
            self._owner,
            frozenset(item.address for item in permitted),
            is_can=self._configured == "CAN",
        )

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
                    if await exchange(command, _owner=self._owner) != ("OK",):
                        raise ElmProtocolError(f"{mode} configuration not acknowledged")
            except (Exception, asyncio.CancelledError) as exc:
                await preserve_cleanup(self._close, exc)
                raise
            self._configured = mode

    async def _close(self) -> None:
        if not self._closed:
            self._closed = True
            self.driver._retire()
            await self.driver.transport.close()

    async def close(self) -> None:
        async with self._lock:
            await self._close()


async def preserve_cleanup(
    close: Callable[[], Awaitable[None]], primary: BaseException
) -> None:
    try:
        await close()
    except (Exception, asyncio.CancelledError) as cleanup:  # noqa: BLE001
        primary.add_note(f"Cleanup failed: {cleanup!r}")
