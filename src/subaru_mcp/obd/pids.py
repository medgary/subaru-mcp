"""Fixed Mode 01 PID registry and decoding contract."""

from types import MappingProxyType
from typing import Final

PID_LENGTHS: Final = MappingProxyType(
    {
        0x00: 4,
        0x04: 1,
        0x05: 1,
        0x06: 1,
        0x07: 1,
        0x0B: 1,
        0x0C: 2,
        0x0D: 1,
        0x0E: 1,
        0x0F: 1,
        0x10: 2,
        0x11: 1,
        0x33: 1,
    }
)


def decode_pid(pid: int, data: bytes) -> float:
    """Decode a supported scalar PID; reject invalid PID or payload length."""
    if type(pid) is not int or pid == 0 or pid not in PID_LENGTHS:
        raise ValueError("Unsupported scalar PID")
    if len(data) != PID_LENGTHS[pid]:
        raise ValueError("Invalid payload length")
    a = data[0]
    if pid in (0x04, 0x11):
        return a * 100 / 255
    if pid in (0x05, 0x0F):
        return float(a - 40)
    if pid in (0x06, 0x07):
        return (a - 128) * 100 / 128
    if pid == 0x0C:
        return int.from_bytes(data, "big") / 4
    if pid == 0x0E:
        return a / 2 - 64
    if pid == 0x10:
        return int.from_bytes(data, "big") / 100
    return float(a)


def supported_pids(data: bytes) -> frozenset[int]:
    """Decode the PID 00 bitmap, including the continuation bit for PID 20."""
    if len(data) != 4:
        raise ValueError("Invalid PID bitmap length")
    bitmap = int.from_bytes(data, "big")
    return frozenset(pid for pid in range(1, 33) if bitmap & (1 << (32 - pid)))
