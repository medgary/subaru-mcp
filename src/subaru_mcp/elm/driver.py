import asyncio
import math
import re

from subaru_mcp.ssm.codec import encode_init, encode_read
from subaru_mcp.transport.base import Transport


class ElmError(Exception):
    pass


class ElmCommandRejected(ElmError):
    pass


class ElmProtocolError(ElmError):
    pass


class ElmEmptyResponse(ElmProtocolError):
    """Prompt received without a data line; the stream is still synchronized."""


class ElmResponseError(ElmError):
    pass


_ALLOWED = frozenset({"ATI", "ATE0", "ATL0", "ATS0"})
_DETECTION_ALLOWED = frozenset({"ATSP0", "0100", "ATDP", "ATDPN"})
_OBD_ALLOWED = frozenset(
    {
        "0100",
        "0104",
        "0105",
        "0106",
        "0107",
        "010B",
        "010C",
        "010D",
        "010E",
        "010F",
        "0110",
        "0111",
        "0120",
        "0133",
    }
)
_SSM_CONFIG_ALLOWED = frozenset({"ATSP6", "ATCAF1", "ATH0", "ATSH7E0", "ATCRA7E8"})
_SSM_KLINE_CONFIG_ALLOWED = frozenset({"ATSP3", "ATIB48", "ATH1", "ATBI", "ATSH8010F0"})
# ATST is bounded on purpose: 0A is short enough to keep the gap between
# continuation frames inside the window of the ECU, FF is the longest window for
# the answer to the completed request, 32 is the adapter default to restore.
_SSM_CAF0_CONFIG_ALLOWED = frozenset(
    {"ATCAF0", "ATCAF1", "ATSH7E0", "ATCRA7E8", "ATST 0A", "ATST FF", "ATST 32"}
)
_FRAME = re.compile(r"[0-9A-F]{16}")
_ERRORS = frozenset({"?", "NO DATA", "STOPPED", "UNABLE TO CONNECT"})


class ElmDriver:
    """Adapter-local exchanges over an already connected, exclusively owned transport."""

    def __init__(
        self, transport: Transport, *, timeout: float = 2.0, max_response: int = 4096
    ) -> None:
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be finite and positive")
        if max_response <= 0:
            raise ValueError("max_response must be positive")
        self.transport = transport
        self.timeout = timeout
        self.max_response = max_response
        self._lock = asyncio.Lock()
        self._owner: object | None = None
        self._retired = False
        self._ssm_reads: dict[int, str] = {}
        self._ssm_frames: frozenset[str] = frozenset()
        self._ssm_stream: Transport | None = None
        self._ssm_generation: int | None = None

    def _claim(self, owner: object) -> None:
        if self._owner is not None or self._retired or self._lock.locked():
            raise ElmProtocolError("Driver unavailable for SSM session")
        self._owner = owner

    def _retire(self) -> None:
        self._retired = True
        self._ssm_reads.clear()
        self._ssm_frames = frozenset()
        self._ssm_stream = None

    def _bind_ssm_reads(
        self, owner: object, addresses: frozenset[int], *, is_can: bool
    ) -> None:
        if (
            self._retired
            or self._owner is not owner
            or self._ssm_stream is not self.transport
        ):
            raise ElmProtocolError("Inactive SSM owner")
        # Build exact single-read frames from the resolved registry, independent
        # of the requested address and of the codec used by the caller.
        prefix = "A800" if is_can else "05A800"
        self._ssm_reads = {address: f"{prefix}{address:06X}" for address in addresses}
        self._ssm_frames = frozenset()

    def _bind_ssm_frames(self, owner: object, frames: frozenset[str]) -> None:
        """Authorize exactly the given segmented frames for one exchange."""
        if (
            self._retired
            or self._owner is not owner
            or self._ssm_stream is not self.transport
        ):
            raise ElmProtocolError("Inactive SSM owner")
        if not frames or any(_FRAME.fullmatch(frame) is None for frame in frames):
            raise ElmCommandRejected("Invalid segmented frame")
        self._ssm_reads = {}
        self._ssm_frames = frames
        self._ssm_generation = getattr(self.transport, "connection_generation", None)

    async def command(self, command: str) -> tuple[str, ...]:
        return await self._exchange(command, _ALLOWED)

    async def protocol_command(self, command: str) -> tuple[str, ...]:
        """Explicit protocol-detection exchange; no arbitrary ECU requests."""
        return await self._exchange(command, _DETECTION_ALLOWED)

    async def obd_command(self, command: str) -> tuple[str, ...]:
        """Explicit read-only Mode 01 exchange."""
        return await self._exchange(command, _OBD_ALLOWED)

    async def ssm_config_command(
        self, command: str, *, _owner: object | None = None
    ) -> tuple[str, ...]:
        """Explicit adapter configuration for SSM2 CAN only."""
        return await self._exchange(command, _SSM_CONFIG_ALLOWED, owner=_owner)

    async def ssm_can_initialize(
        self, *, _owner: object | None = None
    ) -> tuple[str, ...]:
        command = encode_init(True).hex().upper()
        return await self._exchange(command, frozenset({"AA"}), owner=_owner)

    async def ssm_can_read(
        self, address: int, *, _owner: object | None = None
    ) -> tuple[str, ...]:
        command = encode_read([address]).hex().upper()
        return await self._exchange(command, None, owner=_owner, read_address=address)

    async def ssm_caf0_config_command(
        self, command: str, *, _owner: object | None = None
    ) -> tuple[str, ...]:
        """Explicit adapter configuration for a segmented manual exchange."""
        return await self._exchange(command, _SSM_CAF0_CONFIG_ALLOWED, owner=_owner)

    async def ssm_can_frame(
        self, frame: str, *, _owner: object | None = None
    ) -> tuple[str, ...]:
        """Send one pre-authorized eight-byte frame in ``ATCAF0``."""
        return await self._exchange(frame, None, owner=_owner, segmented_frame=frame)

    async def ssm_kline_config_command(
        self, command: str, *, _owner: object | None = None
    ) -> tuple[str, ...]:
        return await self._exchange(command, _SSM_KLINE_CONFIG_ALLOWED, owner=_owner)

    async def ssm_kline_initialize(
        self, *, _owner: object | None = None
    ) -> tuple[str, ...]:
        body = encode_init(False)
        command = (bytes([len(body)]) + body).hex().upper()
        return await self._exchange(command, frozenset({"01BF"}), owner=_owner)

    async def ssm_kline_read(
        self, address: int, *, _owner: object | None = None
    ) -> tuple[str, ...]:
        body = encode_read([address])
        command = (bytes([len(body)]) + body).hex().upper()
        return await self._exchange(command, None, owner=_owner, read_address=address)

    async def _exchange(
        self,
        command: str,
        allowed: frozenset[str] | None,
        *,
        owner: object | None = None,
        read_address: int | None = None,
        segmented_frame: str | None = None,
    ) -> tuple[str, ...]:
        if allowed is not None and command not in allowed:
            raise ElmCommandRejected("Command is not allowed")
        async with self._lock:
            if (
                self._retired
                and (read_address is not None or segmented_frame is not None)
                and owner is self._owner
            ):
                raise ElmCommandRejected("SSM read permission has expired")
            if self._retired or self._owner is not owner:
                raise ElmProtocolError("Driver unavailable for this exchange")
            if allowed is None:
                stream_changed = (
                    self._ssm_stream is not self.transport
                    or self._ssm_generation
                    != getattr(self.transport, "connection_generation", None)
                )
                if read_address is not None:
                    authorized = self._ssm_reads.get(read_address) == command
                elif segmented_frame is not None:
                    authorized = segmented_frame in self._ssm_frames
                else:
                    authorized = False
                if owner is None or not authorized or stream_changed:
                    raise ElmCommandRejected("SSM read not authorized for this session")
            elif owner is not None:
                # Configuration or a new identity exchange invalidates earlier grants.
                self._ssm_reads.clear()
                self._ssm_stream = self.transport
                self._ssm_generation = getattr(
                    self.transport, "connection_generation", None
                )
            try:
                async with asyncio.timeout(self.timeout):
                    await self.transport.write(command.encode("ascii") + b"\r")
                    return await self._read_response(command)
            except ElmResponseError:
                # A complete, framed adapter error leaves the stream synchronized.
                raise
            except (Exception, asyncio.CancelledError) as exc:
                # A silent continuation frame is a normal part of a manual
                # transfer: the prompt arrived, so the stream is synchronized
                # and the exchange may go on.
                if not (
                    isinstance(exc, ElmEmptyResponse) and segmented_frame is not None
                ):
                    if self._owner is not None:
                        self._retire()
                    try:
                        await self.transport.close()
                    except (Exception, asyncio.CancelledError) as cleanup:  # noqa: BLE001
                        exc.add_note(f"Cleanup failed: {cleanup!r}")
                raise

    async def _read_response(self, command: str) -> tuple[str, ...]:
        buffer = bytearray()
        while True:
            chunk = await self.transport.read(self.max_response - len(buffer) + 1)
            if not chunk:
                raise ElmProtocolError("Unexpected end of response")
            buffer.extend(chunk)
            if len(buffer) > self.max_response:
                raise ElmProtocolError("Response exceeds size limit")
            if b">" in buffer:
                break
        payload, _, trailing = buffer.partition(b">")
        if trailing.strip(b" \t\r\n"):
            raise ElmProtocolError("Unexpected bytes after prompt")
        try:
            text = payload.decode("ascii")
        except UnicodeDecodeError as exc:
            raise ElmProtocolError("Response is not ASCII") from exc
        if any(
            (ord(char) < 32 and char not in "\r\n\t") or ord(char) == 127
            for char in text
        ):
            raise ElmProtocolError("Unexpected control character")
        lines = tuple(
            line.strip()
            for line in text.replace("\r", "\n").split("\n")
            if line.strip() and line.strip() not in {command, "SEARCHING..."}
        )
        if not lines:
            raise ElmEmptyResponse("Empty response")
        if any(line in _ERRORS for line in lines):
            if len(lines) != 1:
                raise ElmProtocolError("Mixed or multiple adapter error lines")
            raise ElmResponseError(lines[0])
        return lines
