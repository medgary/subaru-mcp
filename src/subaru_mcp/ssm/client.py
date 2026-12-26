"""Read-only SSM2 client independent of the physical transport."""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, replace

from subaru_mcp.registry.model import ParameterDefinition
from subaru_mcp.ssm.codec import (
    EcuIdentity,
    SsmCodecError,
    decode_init,
    decode_read,
    encode_read,
)
from subaru_mcp.ssm.transport import SsmTransport, preserve_cleanup


class SsmClientError(RuntimeError):
    """Invalid client state or unavailable capability information."""


@dataclass(frozen=True)
class SsmReading:
    address: int
    value: int
    raw: bytes


class SsmClient:
    """Own a transport exclusively for one diagnostic session."""

    def __init__(self, transport: SsmTransport) -> None:
        self._transport = transport
        self._lock = asyncio.Lock()
        self._identity: EcuIdentity | None = None
        self._permitted: dict[int, ParameterDefinition] = {}
        self._closed = False

    def _ensure_open(self) -> None:
        if self._closed:
            raise SsmClientError("SSM client is closed")

    def _require_identity(self) -> EcuIdentity:
        self._ensure_open()
        if self._identity is None:
            raise SsmClientError("SSM client is not initialized")
        return self._identity

    async def initialize(self) -> EcuIdentity:
        async with self._lock:
            self._ensure_open()
            if self._identity is not None:
                return self._identity
            try:
                body = await self._transport.initialize()
                self._identity = decode_init(body, is_can=body[:1] == b"\xea")
                policy = getattr(self._transport, "read_policy", None)
                if policy is not None:
                    self._permitted = {
                        item.address: item for item in policy.resolve(self._identity)
                    }
            except (Exception, asyncio.CancelledError) as exc:
                await preserve_cleanup(self._close, exc)
                raise
            return self._identity

    def require_definition(
        self, definition: ParameterDefinition, *, for_read: bool = True
    ) -> None:
        # A terminal failure callback may still validate a pending profile.
        # The owner discards it on exit. Only an active identity permits I/O.
        if for_read:
            self._require_identity()
        trusted = self._permitted.get(definition.address)
        if (
            trusted is None
            or replace(
                trusted, priority=definition.priority, target_hz=definition.target_hz
            )
            != definition
        ):
            raise PermissionError("Parameter not authorized for this SSM session")

    def supports(self, byte_index: int, bit: int) -> bool:
        if type(byte_index) is not int or byte_index < 8:
            raise ValueError("Expected a RomRaider byte index of at least 8")
        if type(bit) is not int or not 0 <= bit <= 7:
            raise ValueError("Expected a bit index from 0 to 7")
        capabilities = self._require_identity().capabilities
        index = byte_index - 8
        if index >= len(capabilities):
            raise SsmClientError("Capability byte unavailable")
        return bool(capabilities[index] & (1 << bit))

    async def read_address(self, address: int) -> SsmReading:
        return (await self.read_addresses((address,)))[0]

    async def read_addresses(self, addresses: Sequence[int]) -> tuple[SsmReading, ...]:
        async with self._lock:
            self._require_identity()
            if not isinstance(addresses, Sequence) or isinstance(
                addresses, (str, bytes, bytearray)
            ):
                raise SsmCodecError("Expected a sequence of integer addresses")
            snapshot = tuple(addresses)
            if not snapshot:
                raise SsmCodecError("Expected at least one address")
            for address in snapshot:
                encode_read((address,))
            if any(address not in self._permitted for address in snapshot):
                raise PermissionError("Address not authorized for this SSM session")
            readings = []
            try:
                for address in snapshot:
                    body = await self._transport.read_address(address)
                    value = decode_read(body, count=1)[0]
                    readings.append(SsmReading(address, value, body))
            except (Exception, asyncio.CancelledError) as exc:
                await preserve_cleanup(self._close, exc)
                raise
            return tuple(readings)

    async def _close(self) -> None:
        if not self._closed:
            self._closed = True
            self._identity = None
            await self._transport.close()

    async def close(self) -> None:
        async with self._lock:
            await self._close()
