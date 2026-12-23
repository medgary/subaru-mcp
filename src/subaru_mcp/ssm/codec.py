"""Pure, read-only SSM2 packet codec (no transport I/O)."""

from collections.abc import Sequence
from dataclasses import dataclass

_MAX_ADDRESSES = 84


class SsmCodecError(ValueError):
    """Invalid SSM2 packet or argument."""


@dataclass(frozen=True)
class EcuIdentity:
    ssm_id: bytes
    rom_id: bytes
    capabilities: bytes


def encode_init(is_can: bool) -> bytes:
    if not isinstance(is_can, bool):
        raise SsmCodecError("Expected a boolean CAN selector")
    return b"\xaa" if is_can else b"\xbf"


def encode_read(addresses: Sequence[int]) -> bytes:
    if not isinstance(addresses, Sequence) or isinstance(
        addresses, (str, bytes, bytearray)
    ):
        raise SsmCodecError("Expected a sequence of integer addresses")
    if not 1 <= len(addresses) <= _MAX_ADDRESSES:
        raise SsmCodecError("Expected 1 to 84 addresses")
    body = bytearray(b"\xa8\x00")
    for address in addresses:
        if type(address) is not int or not 0 <= address <= 0xFFFFFF:
            raise SsmCodecError("Expected a 24-bit integer address")
        body.extend(address.to_bytes(3, "big"))
    return bytes(body)


def encode_kline(body: bytes) -> bytes:
    if not isinstance(body, bytes):
        raise SsmCodecError("Expected bytes")
    if body != b"\xbf" and not (
        body.startswith(b"\xa8\x00")
        and 5 <= len(body) <= 2 + 3 * _MAX_ADDRESSES
        and (len(body) - 2) % 3 == 0
    ):
        raise SsmCodecError("Unsupported or malformed K-Line request")
    frame = b"\x80\x10\xf0" + bytes([len(body)]) + body
    return frame + bytes([sum(frame) & 0xFF])


def decode_kline(frame: bytes) -> bytes:
    if not isinstance(frame, bytes) or len(frame) < 6:
        raise SsmCodecError("Truncated or invalid K-Line frame")
    if frame[:3] != b"\x80\xf0\x10":
        raise SsmCodecError("Invalid K-Line response header")
    if frame[3] == 0 or len(frame) != frame[3] + 5:
        raise SsmCodecError("Invalid K-Line body length")
    if (sum(frame[:-1]) & 0xFF) != frame[-1]:
        raise SsmCodecError("Invalid K-Line checksum")
    return frame[4:-1]


def decode_init(body: bytes, *, is_can: bool) -> EcuIdentity:
    if not isinstance(is_can, bool):
        raise SsmCodecError("Expected a boolean CAN selector")
    opcode = 0xEA if is_can else 0xFF
    if not isinstance(body, bytes) or len(body) < 9 or body[0] != opcode:
        raise SsmCodecError("Invalid SSM2 identification response")
    return EcuIdentity(body[1:4], body[4:9], body[9:])


def decode_read(body: bytes, *, count: int) -> bytes:
    if type(count) is not int or not 1 <= count <= _MAX_ADDRESSES:
        raise SsmCodecError("Expected 1 to 84 response bytes")
    if not isinstance(body, bytes) or len(body) != count + 1 or body[0] != 0xE8:
        raise SsmCodecError("Invalid SSM2 read response")
    return body[1:]
