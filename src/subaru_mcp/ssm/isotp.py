"""ISO 15765-2 framing helpers for manual SSM2 group requests.

The ELM327 with ``ATCAF1`` refuses a request body longer than 7 bytes, so a
group of two or more addresses has to be segmented by hand: ``ATCAF0``, a first
frame, wait for the flow control of the ECU and then the continuation frames.

This module is pure: it builds frames and reads the fields of an answer, it
never touches a transport. Every frame is padded to eight bytes with zeroes,
which is what the adapter on the reference car accepted.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import IntEnum

FRAME_BYTES = 8
PAD_BYTE = 0x00
_FIRST_FRAME_CAPACITY = 6
_CONTINUATION_CAPACITY = 7
_SINGLE_FRAME_CAPACITY = 7


class IsotpError(ValueError):
    """Malformed frame or unsupported segmentation."""


class FlowStatus(IntEnum):
    CONTINUE = 0
    WAIT = 1
    OVERFLOW = 2


@dataclass(frozen=True)
class FlowControl:
    """Decoded ``3x`` frame of the receiving side."""

    status: FlowStatus
    block_size: int
    separation_time: int

    @property
    def separation_seconds(self) -> float:
        """Minimum gap between frames, resolved from the raw timer value."""
        if self.separation_time <= 0x7F:
            return self.separation_time / 1000.0
        if self.separation_time >= 0xF1:
            return (self.separation_time - 0xF0) / 10000.0
        return 0.0


def encode_frames(body: bytes) -> tuple[bytes, ...]:
    """Split a request body into a first frame and zero or more continuations."""
    if not isinstance(body, bytes):
        raise IsotpError("Expected bytes")
    if len(body) <= _SINGLE_FRAME_CAPACITY:
        raise IsotpError("A body of up to 7 bytes is sent as a single frame")
    if len(body) > 0xFFF:
        raise IsotpError("Body exceeds the 12-bit frame length")
    first = (
        bytes([0x10 | (len(body) >> 8), len(body) & 0xFF])
        + body[:_FIRST_FRAME_CAPACITY]
    )
    frames = [_pad(first)]
    offset = _FIRST_FRAME_CAPACITY
    index = 1
    while offset < len(body):
        chunk = body[offset : offset + _CONTINUATION_CAPACITY]
        frames.append(_pad(bytes([0x20 | index]) + chunk))
        offset += _CONTINUATION_CAPACITY
        index += 1
        if index > 0x0F:
            raise IsotpError("Too many continuation frames")
    return tuple(frames)


def frame_hex(frame: bytes) -> str:
    """Adapter-ready text of one frame."""
    if not isinstance(frame, bytes) or len(frame) != FRAME_BYTES:
        raise IsotpError("Expected one 8-byte frame")
    return frame.hex().upper()


def parse_flow_control(frame: bytes) -> FlowControl:
    """Decode a flow control frame; any other frame type is rejected."""
    if not isinstance(frame, bytes) or len(frame) != FRAME_BYTES:
        raise IsotpError("Expected one 8-byte frame")
    if frame[0] >> 4 != 0x3:
        raise IsotpError("Not a flow control frame")
    try:
        status = FlowStatus(frame[0] & 0x0F)
    except ValueError as exc:
        raise IsotpError("Unknown flow control status") from exc
    return FlowControl(status, frame[1], frame[2])


def parse_single_frame(frame: bytes) -> bytes:
    """Decode a single-frame answer; multi-frame answers stay unsupported."""
    if not isinstance(frame, bytes) or len(frame) != FRAME_BYTES:
        raise IsotpError("Expected one 8-byte frame")
    kind = frame[0] >> 4
    if kind == 0x1:
        raise IsotpError("Multi-frame answer is not supported")
    if kind != 0x0:
        raise IsotpError("Not a single-frame answer")
    length = frame[0] & 0x0F
    if length == 0 or length > _SINGLE_FRAME_CAPACITY:
        raise IsotpError("Invalid single-frame length")
    if any(frame[1 + length :]):
        raise IsotpError("Non-zero padding after the declared length")
    return frame[1 : 1 + length]


def _pad(frame: bytes) -> bytes:
    if len(frame) > FRAME_BYTES:
        raise IsotpError("Frame exceeds eight bytes")
    return frame + bytes([PAD_BYTE]) * (FRAME_BYTES - len(frame))


def parse_frame_line(line: str) -> bytes:
    """Read one adapter line that must carry exactly one eight-byte frame."""
    compact = line.replace(" ", "")
    if len(compact) != 2 * FRAME_BYTES:
        raise IsotpError("Expected a single eight-byte frame")
    try:
        return bytes.fromhex(compact)
    except ValueError as exc:
        raise IsotpError("Frame is not hexadecimal") from exc


def request_frames(addresses: Sequence[int]) -> tuple[bytes, ...]:
    """Frames of one ``A8 00`` request for two or more addresses."""
    from subaru_mcp.ssm.codec import encode_read

    return encode_frames(encode_read(addresses))
