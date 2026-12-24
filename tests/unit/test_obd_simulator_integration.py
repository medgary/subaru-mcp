"""Acceptance tests for generated OBD simulator bitmaps."""

import pytest

from subaru_mcp.simulator.ecu import VirtualEcu
from subaru_mcp.simulator.elm import VirtualElm


def adapter(payloads: dict[int, bytes], code: str = "6") -> VirtualElm:
    ecu = VirtualEcu(ssm_id=b"123", rom_id=b"ABCDE", capabilities=b"", memory={})
    elm = VirtualElm(ecu, protocol=code, obd=payloads)
    elm.exchange("ATE0")
    elm.exchange("ATS0")
    return elm


@pytest.mark.parametrize("code", ["3", "6"])
@pytest.mark.parametrize(
    ("payloads", "first", "second"),
    [
        ({}, b"410000000000\r>", b"NO DATA\r>"),
        ({12: b"\x1f\x40"}, b"410000100000\r>", b"NO DATA\r>"),
        ({51: b"\x64"}, b"410000000001\r>", b"412000002000\r>"),
        ({12: b"\x1f\x40", 51: b"\x64"}, b"410000100001\r>", b"412000002000\r>"),
    ],
)
def test_generated_bitmaps(
    code: str, payloads: dict[int, bytes], first: bytes, second: bytes
) -> None:
    elm = adapter(payloads, code)
    assert elm.exchange("0100") == first
    assert elm.exchange("0120") == second


def test_replacement_updates_both_groups() -> None:
    elm = adapter({12: b"\x1f\x40"})
    elm.set_obd_payloads({51: b"\x64"})
    assert elm.exchange("0100") == b"410000000001\r>"
    assert elm.exchange("0120") == b"412000002000\r>"
    assert elm.exchange("010C") == b"NO DATA\r>"
    elm.set_obd_payloads({})
    assert elm.exchange("0100") == b"410000000000\r>"
    assert elm.exchange("0120") == b"NO DATA\r>"


def test_second_group_formatting() -> None:
    elm = adapter({51: b"\x64"})
    elm.exchange("ATS1")
    elm.exchange("ATL1")
    elm.exchange("ATE1")
    assert elm.exchange("0120") == b"0120\r\n41 20 00 00 20 00\r\n>"


def test_scalar_baro_unchanged() -> None:
    elm = adapter({51: b"\x64"})
    assert elm.exchange("0133") == b"413364\r>"
    assert elm.exchange("0140") == b"NO DATA\r>"
