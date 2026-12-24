"""Boundary and codec interoperability checks for the virtual ECU."""

from types import MappingProxyType

import pytest

from subaru_mcp.simulator.ecu import VirtualEcu, VirtualEcuError
from subaru_mcp.ssm.codec import (
    decode_init,
    decode_kline,
    decode_read,
    encode_init,
    encode_kline,
    encode_read,
)


@pytest.mark.parametrize("size", [0, 1, 246])
@pytest.mark.parametrize("is_can", [True, False])
def test_identity_boundaries(size, is_can):
    ssm_id = b"\x00\xff\x80"
    rom_id = b"\xff\x00\x81\x01\xfe"
    capabilities = bytes(range(size))
    ecu = VirtualEcu(ssm_id=ssm_id, rom_id=rom_id, capabilities=capabilities, memory={})
    request = encode_init(is_can)
    body = ecu.handle_request(request, is_can=is_can)
    assert len(body) == 9 + size
    if not is_can:
        frame = b"\x80\xf0\x10" + bytes([len(body)]) + body
        body = decode_kline(frame + bytes([sum(frame) & 255]))
    identity = decode_init(body, is_can=is_can)
    assert (identity.ssm_id, identity.rom_id, identity.capabilities) == (
        ssm_id,
        rom_id,
        capabilities,
    )
    assert ecu.handle_request(request, is_can=is_can) == body


def test_empty_memory():
    ecu = VirtualEcu(ssm_id=b"123", rom_id=b"ABCDE", capabilities=b"", memory={})
    with pytest.raises(VirtualEcuError):
        ecu.set_value(0, 0)
    with pytest.raises(VirtualEcuError):
        ecu.handle_request(encode_read([0]), is_can=False)
    with pytest.raises(VirtualEcuError):
        ecu.read_address(0)


@pytest.mark.parametrize("address", [0, 0xFFFFFF])
@pytest.mark.parametrize("value", [0, 255])
def test_boundary_mutation(address, value):
    ecu = VirtualEcu(
        ssm_id=b"123", rom_id=b"ABCDE", capabilities=b"", memory={address: 42}
    )
    ecu.set_value(address, value)
    assert ecu.read_address(address) == value
    assert decode_read(
        ecu.handle_request(encode_read([address]), is_can=True), count=1
    ) == bytes([value])


def test_mapping_snapshot():
    source = {0: 1}
    ecu = VirtualEcu(
        ssm_id=b"123",
        rom_id=b"ABCDE",
        capabilities=b"",
        memory=MappingProxyType(source),
    )
    source.clear()
    ecu.set_value(0, 2)
    assert ecu.read_address(0) == 2
    assert not source


@pytest.mark.parametrize(
    "body",
    [
        b"\xb0\x00\x00\x00\xff",
        b"\xb8\x00",
        b"\xa8\x01\x00\x00\x00",
        b"\xa8\x00\x00\x00\x00\x00",
    ],
)
def test_rejected_request_preserves_state(body):
    ecu = VirtualEcu(
        ssm_id=b"123", rom_id=b"ABCDE", capabilities=b"", memory={0: 42, 1: 17}
    )
    request = encode_read([0, 1, 0])
    before = ecu.handle_request(request, is_can=False)
    with pytest.raises(VirtualEcuError):
        ecu.handle_request(body, is_can=False)
    assert ecu.handle_request(request, is_can=False) == before


@pytest.mark.parametrize("count", [1, 2, 84])
def test_kline_codec_roundtrip(count):
    memory = {0: 0, 0xFFFFFF: 255}
    ecu = VirtualEcu(ssm_id=b"123", rom_id=b"ABCDE", capabilities=b"", memory=memory)
    addresses = ([0xFFFFFF, 0] * 42)[:count]
    request = encode_read(addresses)
    frame = encode_kline(request)
    assert frame[3] == len(request)
    assert frame[-1] == sum(frame[:-1]) & 255
    response = ecu.handle_request(frame[4:-1], is_can=False)
    reply = b"\x80\xf0\x10" + bytes([len(response)]) + response
    decoded = decode_kline(reply + bytes([sum(reply) & 255]))
    assert decode_read(decoded, count=count) == bytes(memory[a] for a in addresses)
