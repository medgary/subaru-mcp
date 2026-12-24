"""Additional acceptance tests for immutable OBD capability evidence."""

from dataclasses import FrozenInstanceError, replace
from typing import Any

import pytest

from subaru_mcp.obd.evidence import ObdCapabilityEvidence


class BytesSubclass(bytes):
    pass


@pytest.mark.parametrize("prefix", [bytes(3), b"\xff" * 3])
def test_all_continuation_values(prefix: bytes) -> None:
    for value in range(256):
        first = prefix + bytes([value])
        assert ObdCapabilityEvidence(first).first == first
        if value % 2:
            assert ObdCapabilityEvidence(first, bytes(4)).second == bytes(4)
        else:
            with pytest.raises(ValueError):
                ObdCapabilityEvidence(first, bytes(4))


@pytest.mark.parametrize("invalid", [BytesSubclass(bytes(4)), memoryview(bytes(4))])
def test_strict_types(invalid: Any) -> None:
    with pytest.raises(ValueError):
        ObdCapabilityEvidence(invalid)
    with pytest.raises(ValueError):
        ObdCapabilityEvidence(b"\x00\x00\x00\x01", invalid)


def test_preserve_bitmap_bytes() -> None:
    first = bytes.fromhex("A5 5A 80 01")
    second = bytes.fromhex("80 00 20 01")
    evidence = ObdCapabilityEvidence(first, second)
    assert evidence.first == first
    assert evidence.second == second


def test_distinct_evidence_states() -> None:
    continuation = b"\x00\x00\x00\x01"
    states = {
        ObdCapabilityEvidence(),
        ObdCapabilityEvidence(bytes(4)),
        ObdCapabilityEvidence(continuation),
        ObdCapabilityEvidence(continuation, bytes(4)),
    }
    assert len(states) == 4
    assert ObdCapabilityEvidence(continuation, bytes(4)) in states


def test_second_field_immutable() -> None:
    evidence = ObdCapabilityEvidence(b"\x00\x00\x00\x01", bytes(4))
    with pytest.raises(FrozenInstanceError):
        evidence.second = None  # type: ignore[misc]


def test_replace_validates_and_preserves_original() -> None:
    original = ObdCapabilityEvidence(b"\x00\x00\x00\x01", bytes(4))
    with pytest.raises(ValueError):
        replace(original, first=bytes(4))
    with pytest.raises(ValueError):
        replace(original, first=None)
    partial = replace(original, second=None)
    assert partial.second is None
    assert original.second == bytes(4)


def test_dictionary_value_semantics() -> None:
    first = b"\x00\x00\x00\x01"
    evidence = ObdCapabilityEvidence(first, bytes(4))
    cache = {evidence: "complete"}
    assert cache[ObdCapabilityEvidence(first, bytes(4))] == "complete"
    assert ObdCapabilityEvidence(first) not in cache


def test_independent_sessions() -> None:
    first = b"\x00\x00\x00\x01"
    session_a = ObdCapabilityEvidence(first, bytes(4))
    session_b = ObdCapabilityEvidence(first, b"\x00\x00\x20\x00")
    assert session_a.first == session_b.first
    assert session_a.second != session_b.second
    assert session_a != session_b
