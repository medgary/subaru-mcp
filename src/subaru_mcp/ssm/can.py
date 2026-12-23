"""Read-only SSM2 CAN transport over ELM327 CAF1."""

import asyncio
import re

from subaru_mcp.elm.driver import ElmProtocolError
from subaru_mcp.ssm.codec import SsmCodecError, decode_init, decode_read, encode_read
from subaru_mcp.ssm.transport import SsmElmSession


def _hex_bytes(line: str) -> bytes:
    compact = line.replace(" ", "")
    if not re.fullmatch(r"(?:[0-9A-Fa-f]{2})+", compact):
        raise ElmProtocolError("Invalid CAN response HEX")
    return bytes.fromhex(compact)


def _parse_response(lines: tuple[str, ...]) -> bytes:
    if len(lines) == 1:
        return _hex_bytes(lines[0])
    if not lines or not re.fullmatch(r"[0-9A-Fa-f]{3}", lines[0]):
        raise ElmProtocolError("Missing CAN response length")
    expected = int(lines[0], 16)
    body = bytearray()
    for index, line in enumerate(lines[1:]):
        label, separator, payload = line.partition(":")
        if not separator or label.upper() != f"{index % 16:X}":
            raise ElmProtocolError("Invalid CAN response sequence")
        body.extend(_hex_bytes(payload))
    if not expected or len(body) != expected:
        raise ElmProtocolError("Invalid CAN response length")
    return bytes(body)


class SsmCanTransport:
    """Owns its session exclusively; one diagnostic operation at a time."""

    def __init__(self, session: SsmElmSession) -> None:
        self.session = session
        self._lock = asyncio.Lock()
        self._closed = False
        self._identity: bytes | None = None

    def _ensure_open(self) -> None:
        if self._closed:
            raise ElmProtocolError("CAN transport is closed")

    async def _close(self) -> None:
        if not self._closed:
            self._closed = True
            self._identity = None
            await self.session.close()

    async def initialize(self) -> bytes:
        async with self._lock:
            self._ensure_open()
            if self._identity is not None:
                return self._identity
            try:
                await self.session.configure_can()
                body = _parse_response(await self.session.driver.ssm_can_initialize())
                decode_init(body, is_can=True)
            except SsmCodecError as exc:
                await self._close()
                raise ElmProtocolError("Invalid ECU identity") from exc
            except (Exception, asyncio.CancelledError):
                await self._close()
                raise
            self._identity = body
            return body

    async def read_address(self, address: int) -> bytes:
        async with self._lock:
            self._ensure_open()
            if self._identity is None:
                raise ElmProtocolError("CAN transport is not initialized")
            encode_read([address])
            try:
                body = _parse_response(await self.session.driver.ssm_can_read(address))
                decode_read(body, count=1)
            except SsmCodecError as exc:
                await self._close()
                raise ElmProtocolError("Invalid ECU read response") from exc
            except (Exception, asyncio.CancelledError):
                await self._close()
                raise
            return body

    async def close(self) -> None:
        async with self._lock:
            await self._close()
