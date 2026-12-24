"""Additional bitmap isolation and configuration checks."""

import pytest

from subaru_mcp.simulator.ecu import VirtualEcu
from subaru_mcp.simulator.elm import VirtualElm


def adapter(payloads: dict[int, bytes]) -> VirtualElm:
    ecu = VirtualEcu(ssm_id=b"123", rom_id=b"ABCDE", capabilities=b"", memory={})
    elm = VirtualElm(ecu, obd=payloads)
    elm.exchange("ATE0")
    elm.exchange("ATS0")
    return elm


@pytest.mark.parametrize(
    ("pid", "payload", "expected"),
    [
        (4, b"\x00", "10000000"),
        (16, b"\x00\x00", "00010000"),
        (17, b"\x00", "00008000"),
    ],
)
def test_first_group_boundaries(pid: int, payload: bytes, expected: str) -> None:
    elm = adapter({pid: payload, 51: b"\x64"})
    mask = int(expected, 16) | 1
    assert elm.exchange("0100") == f"4100{mask:08X}\r>".encode()
    assert elm.exchange("0120") == b"412000002000\r>"


@pytest.mark.parametrize("pid", [0, 0x20, 0x40])
def test_bitmap_pid_not_configurable(pid: int) -> None:
    elm = adapter({51: b"\x64"})
    with pytest.raises(ValueError):
        elm.set_obd_payloads({pid: bytes(4)})
    assert elm.exchange("0100") == b"410000000001\r>"
    assert elm.exchange("0120") == b"412000002000\r>"


def test_instance_and_input_isolation() -> None:
    payloads = {51: b"\x64"}
    first = adapter(payloads)
    second = adapter(payloads)
    payloads.clear()
    first.set_obd_payloads({})
    assert first.exchange("0120") == b"NO DATA\r>"
    assert second.exchange("0120") == b"412000002000\r>"
    assert second.exchange("0140") == b"NO DATA\r>"
