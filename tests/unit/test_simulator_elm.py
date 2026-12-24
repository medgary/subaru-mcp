import pytest

from subaru_mcp.simulator.ecu import VirtualEcu
from subaru_mcp.simulator.elm import VirtualElm


def make_adapter(protocol="6"):
    ecu = VirtualEcu(ssm_id=b"123", rom_id=b"ABCDE", capabilities=b"", memory={0xD9: 3})
    return VirtualElm(ecu, protocol=protocol, obd={0x0C: b"\x1f\x40"})


def test_defaults():
    adapter = make_adapter()
    assert adapter.exchange("ATI") == b"ATI\rELM327 v1.5\r>"
    assert adapter.exchange("ATE0") == b"ATE0\rOK\r>"
    assert adapter.exchange("ATI") == b"ELM327 v1.5\r>"
    assert adapter.exchange("ATE1") == b"OK\r>"
    assert adapter.exchange("ATI").startswith(b"ATI\r")


def test_linefeeds():
    adapter = make_adapter()
    adapter.exchange("ATE0")
    adapter.exchange("ATL1")
    assert adapter.exchange("ATI") == b"ELM327 v1.5\r\n>"
    adapter.exchange("ATL0")
    assert adapter.exchange("ATI") == b"ELM327 v1.5\r>"


@pytest.mark.parametrize("code", ["3", "6"])
def test_detection(code):
    adapter = make_adapter(code)
    adapter.exchange("ATE0")
    adapter.exchange("ATS0")
    assert adapter.exchange("ATSP0") == b"OK\r>"
    assert adapter.exchange("0100") == b"410000100000\r>"
    assert adapter.exchange("ATDPN") == f"A{code}\r>".encode()
    assert adapter.exchange("ATDP").endswith(b"\r>")


def test_obd_spaces():
    adapter = make_adapter()
    adapter.exchange("ATE0")
    assert adapter.exchange("010C") == b"41 0C 1F 40\r>"
    adapter.exchange("ATS0")
    assert adapter.exchange("010C") == b"410C1F40\r>"
    assert adapter.exchange("0105") == b"NO DATA\r>"


@pytest.mark.parametrize("code", ["3", "6"])
def test_ssm(code):
    adapter = make_adapter(code)
    adapter.exchange("ATE0")
    adapter.exchange("ATS0")
    config = (
        ["ATSP6", "ATCAF1", "ATH0", "ATSH7E0", "ATCRA7E8"]
        if code == "6"
        else ["ATSP3", "ATIB48", "ATH1", "ATBI", "ATSH8010F0"]
    )
    for command in config:
        assert adapter.exchange(command) == b"OK\r>"
    if code == "6":
        assert adapter.exchange("AA") == b"009\r0: EA3132334142\r1: 434445\r>"
        assert adapter.exchange("A8000000D9") == b"E803\r>"
    else:
        assert adapter.exchange("01BF") == b"80F01009FF31323341424344456D\r>"
        assert adapter.exchange("05A8000000D9") == b"80F01002E8036D\r>"


@pytest.mark.parametrize(
    "command", ["04", "08", "B00000D9FF", "ATSH123", "ATZ", "ATI\r04", ""]
)
def test_rejected(command):
    adapter = make_adapter()
    adapter.exchange("ATE0")
    assert adapter.exchange(command) == b"?\r>"
