import pytest

from subaru_mcp.simulator.ecu import VirtualEcu, VirtualEcuError
from subaru_mcp.ssm.codec import decode_init, decode_read, encode_init, encode_read


def make_ecu(**overrides):
    args = {
        "ssm_id": b"123",
        "rom_id": b"ABCDE",
        "capabilities": bytes(47) + b"\x90",
        "memory": {0: 0, 0xD9: 3, 0xFFFFFF: 255},
    }
    args.update(overrides)
    return VirtualEcu(**args)


@pytest.mark.parametrize("is_can", [True, False])
def test_identity(is_can):
    ecu = make_ecu()
    body = ecu.handle_request(encode_init(is_can), is_can=is_can)
    identity = decode_init(body, is_can=is_can)
    assert identity.ssm_id == b"123"
    assert identity.rom_id == b"ABCDE"
    assert identity.capabilities == bytes(47) + b"\x90"


@pytest.mark.parametrize("is_can", [True, False])
def test_read_order(is_can):
    ecu = make_ecu()
    addresses = [0xD9, 0, 0xFFFFFF, 0xD9]
    body = ecu.handle_request(encode_read(addresses), is_can=is_can)
    assert decode_read(body, count=4) == bytes([3, 0, 255, 3])


def test_mutation():
    ecu = make_ecu()
    ecu.set_value(0xD9, 255)
    assert ecu.read_address(0xD9) == 255
    assert ecu.handle_request(encode_read([0xD9]), is_can=True) == b"\xe8\xff"


def test_isolation():
    memory = {0xD9: 3}
    first = make_ecu(memory=memory)
    second = make_ecu(memory=memory)
    memory[0xD9] = 9
    first.set_value(0xD9, 7)
    assert second.read_address(0xD9) == 3
    assert memory[0xD9] == 9


@pytest.mark.parametrize("address", [-1, 0x1000000, True, 1.5, "D9", 1])
def test_invalid_address(address):
    ecu = make_ecu()
    with pytest.raises(VirtualEcuError):
        ecu.read_address(address)
    with pytest.raises(VirtualEcuError):
        ecu.set_value(address, 1)


@pytest.mark.parametrize("value", [-1, 256, True, 1.5, "3"])
def test_invalid_value(value):
    ecu = make_ecu()
    with pytest.raises(VirtualEcuError):
        ecu.set_value(0xD9, value)
    assert ecu.read_address(0xD9) == 3


@pytest.mark.parametrize(
    "overrides",
    [
        {"ssm_id": b"12"},
        {"rom_id": b"ABCD"},
        {"ssm_id": "123"},
        {"capabilities": bytearray(1)},
        {"capabilities": bytes(247)},
        {"memory": {-1: 0}},
        {"memory": {True: 0}},
        {"memory": {0: 256}},
    ],
)
def test_invalid_configuration(overrides):
    with pytest.raises(VirtualEcuError):
        make_ecu(**overrides)


@pytest.mark.parametrize(
    "body,is_can",
    [
        (b"", True),
        (b"\xbf", True),
        (b"\xaa", False),
        (b"\xaa\x00", True),
        (b"\xa8\x00", True),
        (b"\xa8\x01\x00\x00\xd9", True),
        (b"\xa8\x00\x00", False),
        (b"\xb0\x00\x00\xd9\xff", True),
        (b"\xb8", False),
        (b"\xa0", True),
        (b"\xaa", 1),
        (b"\xa8\x00" + bytes(255), True),
        (bytearray(b"\xaa"), True),
    ],
)
def test_invalid_request(body, is_can):
    ecu = make_ecu()
    with pytest.raises(VirtualEcuError):
        ecu.handle_request(body, is_can=is_can)
    assert ecu.read_address(0xD9) == 3


def test_unknown_batch_address():
    ecu = make_ecu()
    with pytest.raises(VirtualEcuError):
        ecu.handle_request(encode_read([0xD9, 1]), is_can=True)
    assert ecu.read_address(0xD9) == 3


def test_maximum_batch():
    ecu = make_ecu()
    request = encode_read([0xD9] * 84)
    assert ecu.handle_request(request, is_can=True) == b"\xe8" + bytes([3]) * 84
