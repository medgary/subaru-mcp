"""Read-only SSM2 K-Line transport over ELM327."""

import asyncio
import re

from subaru_mcp.elm.driver import ElmProtocolError
from subaru_mcp.ssm.codec import (
    SsmCodecError,
    decode_init,
    decode_kline,
    decode_read,
    encode_read,
)
from subaru_mcp.ssm.policy import SsmReadPolicy
from subaru_mcp.ssm.transport import SsmElmSession, preserve_cleanup


def _parse_response(lines: tuple[str, ...]) -> bytes:
    if len(lines) != 1:
        raise ElmProtocolError("Expected one K-Line response frame")
    compact = lines[0].replace(" ", "")
    if not re.fullmatch(r"(?:[0-9A-Fa-f]{2})+", compact):
        raise ElmProtocolError("Invalid K-Line response HEX")
    return decode_kline(bytes.fromhex(compact))


class SsmKlineTransport:
    """Owns its session exclusively; one diagnostic operation at a time."""

    def __init__(self, session: SsmElmSession) -> None:
        self.session = session
        self._lock = asyncio.Lock()
        self._closed = False
        self._identity: bytes | None = None

    @property
    def read_policy(self) -> SsmReadPolicy | None:
        return self.session.read_policy

    def _ensure_open(self) -> None:
        if self._closed:
            raise ElmProtocolError("K-Line transport is closed")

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
                await self.session.configure_kline()
                body = _parse_response(
                    await self.session.driver.ssm_kline_initialize(
                        _owner=self.session._owner
                    )
                )
                self.session._bind_reads(decode_init(body, is_can=False))
            except SsmCodecError as exc:
                await preserve_cleanup(self._close, exc)
                raise ElmProtocolError("Invalid ECU identity") from exc
            except (Exception, asyncio.CancelledError) as exc:
                await preserve_cleanup(self._close, exc)
                raise
            self._identity = body
            return body

    async def read_address(self, address: int) -> bytes:
        async with self._lock:
            self._ensure_open()
            if self._identity is None:
                raise ElmProtocolError("K-Line transport is not initialized")
            encode_read([address])
            try:
                body = _parse_response(
                    await self.session.driver.ssm_kline_read(
                        address, _owner=self.session._owner
                    )
                )
                decode_read(body, count=1)
            except SsmCodecError as exc:
                await preserve_cleanup(self._close, exc)
                raise ElmProtocolError("Invalid ECU read response") from exc
            except (Exception, asyncio.CancelledError) as exc:
                await preserve_cleanup(self._close, exc)
                raise
            return body

    async def close(self) -> None:
        async with self._lock:
            await self._close()
