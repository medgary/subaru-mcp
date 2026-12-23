import pytest

from subaru_mcp.obd.pids import decode_pid, supported_pids


@pytest.mark.parametrize(
    ("pid", "payload", "expected"),
    [
        (0x04, "80", 128 * 100 / 255),
        (0x05, "64", 60),
        (0x06, "80", 0),
        (0x07, "40", -50),
        (0x0B, "64", 100),
        (0x0C, "1F40", 2000),
        (0x0D, "50", 80),
        (0x0E, "90", 8),
        (0x0F, "28", 0),
        (0x10, "04D2", 12.34),
        (0x11, "FF", 100),
        (0x33, "65", 101),
    ],
)
def test_decode(pid: int, payload: str, expected: float) -> None:
    assert decode_pid(pid, bytes.fromhex(payload)) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("pid", "payload"), [(0x0C, "01"), (0x05, "0102"), (0x99, "00"), (0, "00000000")]
)
def test_invalid_decode(pid: int, payload: str) -> None:
    with pytest.raises(ValueError):
        decode_pid(pid, bytes.fromhex(payload))


def test_bitmap() -> None:
    assert supported_pids(bytes.fromhex("80100001")) == frozenset({1, 12, 32})


def test_invalid_bitmap() -> None:
    with pytest.raises(ValueError):
        supported_pids(b"\x00")
