import pytest

from subaru_mcp.simulator.ecu import VirtualEcu
from subaru_mcp.simulator.elm import VirtualElm
from subaru_mcp.ssm.codec import decode_kline


def ecu():
    return VirtualEcu(
        ssm_id=b"123", rom_id=b"ABCDE", capabilities=bytes(100), memory={0xD9: 3}
    )


@pytest.mark.parametrize("protocol", ["", "7", "A6"])
def test_invalid_protocol(protocol):
    with pytest.raises(ValueError):
        VirtualElm(ecu(), protocol=protocol)


@pytest.mark.parametrize(
    "obd", [{0: bytes(4)}, {12: b"x"}, {12: bytearray(2)}, {255: b"x"}]
)
def test_invalid_obd(obd):
    with pytest.raises(ValueError):
        VirtualElm(ecu(), obd=obd)


def test_isolation_and_bitmap():
    mapping = {4: b"\x80", 12: b"\x1f\x40", 51: b"\x64"}
    first = VirtualElm(ecu(), obd=mapping)
    second = VirtualElm(ecu())
    mapping.clear()
    first.exchange("ATE0")
    first.exchange("ATS0")
    assert first.exchange("0100") == b"410010100000\r>"
    assert first.exchange("0133") == b"413364\r>"
    assert second.exchange("ATI").startswith(b"ATI\r")
    assert second.exchange("010C").endswith(b"NO DATA\r>")


@pytest.mark.parametrize(
    "command",
    ["ATSP7", "ATSH123", "ATCRA123", "A8000000D9", "AA", "01BF", "ATZ", "04", "08"],
)
def test_rejected_before_configuration(command):
    adapter = VirtualElm(ecu())
    adapter.exchange("ATE0")
    assert adapter.exchange(command) == b"?\r>"


def test_can_long_identity():
    adapter = VirtualElm(ecu())
    for command in ("ATE0", "ATS0", "ATSP6", "ATCAF1", "ATH0", "ATSH7E0", "ATCRA7E8"):
        adapter.exchange(command)
    lines = adapter.exchange("AA").decode().split("\r")
    assert lines[0] == "06D"
    frames = lines[1:-1]
    assert all(line.startswith(f"{i % 16:X}: ") for i, line in enumerate(frames))
    assert bytes.fromhex(
        "".join(line[3:] for line in frames)
    ) == b"\xea123ABCDE" + bytes(100)
    assert adapter.exchange("A800000001") == b"NO DATA\r>"
    assert adapter.exchange("B00000D9FF") == b"?\r>"
    assert adapter.exchange("A8000000D9") == b"E803\r>"


def test_kline_checksum():
    adapter = VirtualElm(ecu(), protocol="3")
    for command in ("ATE0", "ATS0", "ATSP3", "ATIB48", "ATH1", "ATBI", "ATSH8010F0"):
        adapter.exchange(command)
    response = adapter.exchange("01BF")
    assert decode_kline(
        bytes.fromhex(response[:-2].decode())
    ) == b"\xff123ABCDE" + bytes(100)
    assert adapter.exchange("04A8000000D9") == b"?\r>"
