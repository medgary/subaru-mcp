from dataclasses import FrozenInstanceError
from typing import Any

import pytest

from subaru_mcp.obd.evidence import ObdCapabilityEvidence


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (None, None),
        (bytes(4), None),
        (b"\x00\x00\x00\x01", None),
        (b"\x00\x00\x00\x01", bytes(4)),
        (b"\xff" * 4, b"\xff" * 4),
    ],
)
def test_valid_evidence(first: bytes | None, second: bytes | None) -> None:
    evidence = ObdCapabilityEvidence(first, second)
    assert evidence.first is first
    assert evidence.second is second


@pytest.mark.parametrize(
    "invalid", [b"", b"123", b"12345", True, 4, "1234", [], bytearray(4)]
)
def test_invalid_first(invalid: Any) -> None:
    with pytest.raises(ValueError):
        ObdCapabilityEvidence(invalid)


@pytest.mark.parametrize(
    "invalid", [b"", b"123", b"12345", True, 4, "1234", [], bytearray(4)]
)
def test_invalid_second(invalid: Any) -> None:
    with pytest.raises(ValueError):
        ObdCapabilityEvidence(b"\x00\x00\x00\x01", invalid)


@pytest.mark.parametrize("first", [None, bytes(4), b"\xff\xff\xff\xfe"])
def test_second_requires_continuation(first: bytes | None) -> None:
    with pytest.raises(ValueError):
        ObdCapabilityEvidence(first, bytes(4))


def test_defaults() -> None:
    assert ObdCapabilityEvidence() == ObdCapabilityEvidence(None, None)


def test_immutable() -> None:
    evidence = ObdCapabilityEvidence()
    with pytest.raises(FrozenInstanceError):
        evidence.first = bytes(4)  # type: ignore[misc]


def test_value_semantics() -> None:
    first = ObdCapabilityEvidence(bytes(4))
    second = ObdCapabilityEvidence(bytes(4))
    assert first == second
    assert hash(first) == hash(second)
    assert first != ObdCapabilityEvidence()
