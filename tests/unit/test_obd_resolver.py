"""Acceptance tests for OBD-II capability resolution."""

from typing import Any

import pytest

from subaru_mcp.obd.evidence import ObdCapabilityEvidence
from subaru_mcp.registry.capability import CapabilityStatus
from subaru_mcp.registry.model import (
    Capability,
    ParameterDefinition,
    Priority,
    Protocol,
)
from subaru_mcp.registry.obd_resolver import resolve_obd

# Independent expected byte/mask vectors, not calculated by the resolver.
VECTORS = (
    (0x04, 1, 0, 0x10),
    (0x05, 1, 0, 0x08),
    (0x06, 1, 0, 0x04),
    (0x07, 1, 0, 0x02),
    (0x0B, 1, 1, 0x20),
    (0x0C, 2, 1, 0x10),
    (0x0D, 1, 1, 0x08),
    (0x0E, 1, 1, 0x04),
    (0x0F, 1, 1, 0x02),
    (0x10, 2, 1, 0x01),
    (0x11, 1, 2, 0x80),
    (0x33, 1, 2, 0x20),
)


def definition(pid: int = 0x0C, length: int = 2) -> ParameterDefinition:
    return ParameterDefinition(
        f"pid_{pid:02x}",
        "Parameter",
        "",
        Protocol.OBD,
        pid,
        length,
        "unit",
        "obd_pid",
        None,
        Priority.NORMAL,
        2.0,
        "synthetic",
    )


@pytest.mark.parametrize(("pid", "length", "index", "mask"), VECTORS)
@pytest.mark.parametrize("present", [True, False])
def test_scalar_bits(
    pid: int, length: int, index: int, mask: int, present: bool
) -> None:
    bitmap = bytearray(4) if present else bytearray(b"\xff" * 4)
    bitmap[index] = mask if present else 0xFF ^ mask
    evidence = (
        ObdCapabilityEvidence(b"\x00\x00\x00\x01", bytes(bitmap))
        if pid == 0x33
        else ObdCapabilityEvidence(bytes(bitmap))
    )
    parameter = definition(pid, length)
    result = resolve_obd(parameter, evidence)
    assert result.status is (
        CapabilityStatus.SUPPORTED if present else CapabilityStatus.UNSUPPORTED
    )
    assert result.definition is parameter
    assert result.reason.strip()


@pytest.mark.parametrize("evidence", [None, ObdCapabilityEvidence()])
@pytest.mark.parametrize(("pid", "length"), [(0x0C, 2), (0x33, 1)])
def test_missing_first(
    pid: int, length: int, evidence: ObdCapabilityEvidence | None
) -> None:
    assert (
        resolve_obd(definition(pid, length), evidence).status
        is CapabilityStatus.UNKNOWN
    )


@pytest.mark.parametrize("first", [bytes(4), b"\xff\xff\xff\xfe"])
def test_no_continuation(first: bytes) -> None:
    assert (
        resolve_obd(definition(0x33, 1), ObdCapabilityEvidence(first)).status
        is CapabilityStatus.UNSUPPORTED
    )


def test_missing_second() -> None:
    evidence = ObdCapabilityEvidence(b"\x00\x10\x00\x01")
    assert resolve_obd(definition(0x33, 1), evidence).status is CapabilityStatus.UNKNOWN
    assert resolve_obd(definition(), evidence).status is CapabilityStatus.SUPPORTED


@pytest.mark.parametrize("invalid", [None, True, {}, "rpm"])
def test_invalid_definition(invalid: Any) -> None:
    with pytest.raises(ValueError):
        resolve_obd(invalid, None)


@pytest.mark.parametrize("invalid", [True, {}, bytes(4), "bitmap"])
def test_invalid_evidence(invalid: Any) -> None:
    with pytest.raises(ValueError):
        resolve_obd(definition(), invalid)


def test_ssm_rejected() -> None:
    parameter = ParameterDefinition(
        "p70",
        "Roughness",
        "",
        Protocol.SSM,
        0xD9,
        1,
        "count",
        "identity",
        Capability(55, 4),
        Priority.CRITICAL,
        10.0,
        "synthetic",
    )
    with pytest.raises(ValueError):
        resolve_obd(parameter, None)


def test_repeatability_and_preservation() -> None:
    parameter = definition(0x33, 1)
    evidence = ObdCapabilityEvidence(b"\x00\x00\x00\x01", b"\x00\x00\x20\x00")
    first = resolve_obd(parameter, evidence)
    assert first == resolve_obd(parameter, evidence)
    assert first.definition is parameter
    assert evidence.first == b"\x00\x00\x00\x01"
    assert evidence.second == b"\x00\x00\x20\x00"
    assert resolve_obd(parameter, None).status is CapabilityStatus.UNKNOWN
