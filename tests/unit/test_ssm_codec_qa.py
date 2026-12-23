import pytest

from subaru_mcp.ssm.codec import (
    SsmCodecError,
    decode_init,
    decode_kline,
    decode_read,
    encode_init,
    encode_kline,
    encode_read,
)


@pytest.mark.parametrize("count", [1, 2, 42, 84])
def test_request_boundaries(count: int) -> None:
    addresses = [0xFFFFFF - i for i in range(count)]
    body = encode_read(addresses)
    frame = encode_kline(body)
    assert frame[:4] == bytes([0x80, 0x10, 0xF0, 2 + 3 * count])
    assert frame[4:-1] == body
    assert frame[-1] == sum(frame[:-1]) % 256
    decoded = [int.from_bytes(body[i : i + 3], "big") for i in range(2, len(body), 3)]
    assert decoded == addresses


@pytest.mark.parametrize("length", [1, 9, 254, 255])
def test_response_boundaries(length: int) -> None:
    body = bytes([0xFF]) * length
    frame = bytes([0x80, 0xF0, 0x10, length]) + body
    assert decode_kline(frame + bytes([sum(frame) % 256])) == body


@pytest.mark.parametrize("index", range(7))
def test_single_bit_corruption(index: int) -> None:
    frame = bytearray.fromhex("80F01002E8036D")
    frame[index] ^= 1
    with pytest.raises(SsmCodecError):
        decode_kline(bytes(frame))


@pytest.mark.parametrize("value", [None, 1, "123", b"123", bytearray(b"123"), {1: 2}])
def test_invalid_address_container(value: object) -> None:
    with pytest.raises(SsmCodecError):
        encode_read(value)  # type: ignore[arg-type]


@pytest.mark.parametrize("value", [0, 1, None, "CAN"])
def test_invalid_can_selector(value: object) -> None:
    with pytest.raises(SsmCodecError):
        encode_init(value)  # type: ignore[arg-type]
    with pytest.raises(SsmCodecError):
        decode_init(b"\xff123ABCDE", is_can=value)  # type: ignore[arg-type]


def test_oversized_raw_request() -> None:
    with pytest.raises(SsmCodecError):
        encode_kline(b"\xa8\x00" + bytes(255))


def test_binary_identity() -> None:
    identity = decode_init(bytes.fromhex("EA00FF80123400FF8000FF"), is_can=True)
    assert identity.ssm_id == bytes.fromhex("00FF80")
    assert identity.rom_id == bytes.fromhex("123400FF80")
    assert identity.capabilities == bytes.fromhex("00FF")


def test_tuple_addresses_and_duplicate_values() -> None:
    assert encode_read((0xD9, 0xD9)) == bytes.fromhex("A8000000D90000D9")
    assert decode_read(b"\xe8\x03\x03", count=2) == b"\x03\x03"
