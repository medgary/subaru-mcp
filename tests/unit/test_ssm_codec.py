from dataclasses import FrozenInstanceError

import pytest

from subaru_mcp.ssm.codec import (
    EcuIdentity,
    SsmCodecError,
    decode_init,
    decode_kline,
    decode_read,
    encode_init,
    encode_kline,
    encode_read,
)


@pytest.mark.parametrize("is_can,expected", [(False, b"\xbf"), (True, b"\xaa")])
def test_init(is_can: bool, expected: bytes) -> None:
    assert encode_init(is_can) == expected


def test_read_order() -> None:
    assert encode_read([0xD9, 0, 0xFFFFFF, 0xD9]) == bytes.fromhex(
        "A800 0000D9 000000 FFFFFF 0000D9"
    )


def test_read_maximum() -> None:
    assert encode_read([0] * 84) == b"\xa8\x00" + bytes(252)


@pytest.mark.parametrize("addresses", [[], [0] * 85, [-1], [0x1000000], [True], [1.5]])
def test_invalid_addresses(addresses: list[int]) -> None:
    with pytest.raises(SsmCodecError):
        encode_read(addresses)


@pytest.mark.parametrize(
    "body,frame",
    [("BF", "8010F001BF40"), ("A8000000D9", "8010F005A8000000D906")],
)
def test_kline_request(body: str, frame: str) -> None:
    assert encode_kline(bytes.fromhex(body)) == bytes.fromhex(frame)


@pytest.mark.parametrize(
    "body", ["", "AA", "B0", "B8", "A0", "A8010000D9", "A800", "A80000", "BF00"]
)
def test_forbidden_body(body: str) -> None:
    with pytest.raises(SsmCodecError):
        encode_kline(bytes.fromhex(body))


def test_kline_response() -> None:
    assert decode_kline(bytes.fromhex("80F01002E8036D")) == b"\xe8\x03"


@pytest.mark.parametrize(
    "frame",
    [
        "",
        "80F01002E803",
        "80F01002E8036D00",
        "80F01002E8036E",
        "8010F001BF40",
        "81F01002E8036E",
        "80F01003E8036E",
        "80F0100080",
    ],
)
def test_invalid_frame(frame: str) -> None:
    with pytest.raises(SsmCodecError):
        decode_kline(bytes.fromhex(frame))


@pytest.mark.parametrize("is_can,opcode", [(False, 0xFF), (True, 0xEA)])
@pytest.mark.parametrize("capabilities", [b"", b"\x01\x80"])
def test_identity(is_can: bool, opcode: int, capabilities: bytes) -> None:
    body = bytes([opcode]) + b"123ABCDE" + capabilities
    identity = decode_init(body, is_can=is_can)
    assert identity == EcuIdentity(b"123", b"ABCDE", capabilities)
    with pytest.raises(FrozenInstanceError):
        identity.rom_id = b"other"


@pytest.mark.parametrize(
    "body", [b"", b"\xff123ABCD", b"\xea123ABCDE", b"\xe8123ABCDE"]
)
def test_invalid_identity(body: bytes) -> None:
    with pytest.raises(SsmCodecError):
        decode_init(body, is_can=False)


@pytest.mark.parametrize("values", [b"\x03", bytes(range(84))])
def test_read_response(values: bytes) -> None:
    assert decode_read(b"\xe8" + values, count=len(values)) == values


@pytest.mark.parametrize(
    "body,count",
    [
        (b"", 1),
        (b"\xe8", 1),
        (b"\xe8\x01\x02", 1),
        (b"\xa8\x01", 1),
        (b"\xe8", 0),
        (b"\xe8", -1),
        (b"\xe8" + bytes(85), 85),
        (b"\xe8\x01", True),
    ],
)
def test_invalid_read_response(body: bytes, count: int) -> None:
    with pytest.raises(SsmCodecError):
        decode_read(body, count=count)
