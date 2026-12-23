from dataclasses import FrozenInstanceError

import pytest

from subaru_mcp.obd.client import ObdReading
from subaru_mcp.obd.pids import PID_LENGTHS, decode_pid, supported_pids


@pytest.mark.parametrize(
    "pid,data,expected",
    [
        (4, b"\x00", 0),
        (4, b"\xff", 100),
        (5, b"\x00", -40),
        (6, b"\x00", -100),
        (7, b"\xff", 99.21875),
        (12, b"\xff\xff", 16383.75),
        (14, b"\x00", -64),
        (16, b"\xff\xff", 655.35),
    ],
)
def test_boundaries(pid: int, data: bytes, expected: float) -> None:
    assert decode_pid(pid, data) == pytest.approx(expected)


def test_immutable() -> None:
    with pytest.raises(TypeError):
        PID_LENGTHS[12] = 1  # type: ignore[index]
    reading = ObdReading(12, 2000, ("410C1F40",))
    with pytest.raises(FrozenInstanceError):
        reading.value = 0  # type: ignore[misc]


def test_bitmap_boundaries() -> None:
    assert supported_pids(bytes(4)) == frozenset()
    assert supported_pids(b"\xff" * 4) == frozenset(range(1, 33))
