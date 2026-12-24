"""Independent bitmap isolation and registry acceptance checks."""

from dataclasses import FrozenInstanceError

import pytest

from subaru_mcp.obd.evidence import ObdCapabilityEvidence
from subaru_mcp.registry.capability import CapabilityStatus
from subaru_mcp.registry.model import (
    ParameterDefinition,
    ParameterRegistry,
    Priority,
    Protocol,
)
from subaru_mcp.registry.obd_resolver import resolve_obd

VECTORS = (
    (4, 1, 0, 0x10),
    (5, 1, 0, 0x08),
    (6, 1, 0, 0x04),
    (7, 1, 0, 0x02),
    (11, 1, 1, 0x20),
    (12, 2, 1, 0x10),
    (13, 1, 1, 0x08),
    (14, 1, 1, 0x04),
    (15, 1, 1, 0x02),
    (16, 2, 1, 0x01),
    (17, 1, 2, 0x80),
    (51, 1, 2, 0x20),
)


def parameter(pid: int, length: int) -> ParameterDefinition:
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
def test_one_hot_isolation(pid: int, length: int, index: int, mask: int) -> None:
    definition = parameter(pid, length)
    for byte_index in range(4):
        for bit in range(8):
            bitmap = bytearray(4)
            bitmap[byte_index] = 1 << bit
            evidence = (
                ObdCapabilityEvidence(bytes.fromhex("00000001"), bytes(bitmap))
                if pid == 51
                else ObdCapabilityEvidence(bytes(bitmap))
            )
            expected = (
                CapabilityStatus.SUPPORTED
                if byte_index == index and bitmap[byte_index] == mask
                else CapabilityStatus.UNSUPPORTED
            )
            assert resolve_obd(definition, evidence).status is expected


def test_bitmap_independence() -> None:
    rpm = parameter(12, 2)
    baro = parameter(51, 1)
    for first in ("00100001", "00000001"):
        for second in ("00002000", "00000000", "ffffffff"):
            evidence = ObdCapabilityEvidence(
                bytes.fromhex(first), bytes.fromhex(second)
            )
            assert (
                resolve_obd(rpm, evidence).status is CapabilityStatus.SUPPORTED
            ) == (first == "00100001")
            assert (
                resolve_obd(baro, evidence).status is CapabilityStatus.SUPPORTED
            ) == (second != "00000000")


def test_continuation_isolation() -> None:
    rpm = parameter(12, 2)
    baro = parameter(51, 1)
    clear = ObdCapabilityEvidence(bytes.fromhex("00100000"))
    set_bit = ObdCapabilityEvidence(bytes.fromhex("00100001"))
    assert resolve_obd(rpm, clear) == resolve_obd(rpm, set_bit)
    assert resolve_obd(baro, clear).status is CapabilityStatus.UNSUPPORTED
    assert resolve_obd(baro, set_bit).status is CapabilityStatus.UNKNOWN


def test_registry_integration() -> None:
    definitions = tuple(parameter(pid, length) for pid, length, _, _ in VECTORS)
    registry = ParameterRegistry(definitions)
    evidence = ObdCapabilityEvidence(
        bytes.fromhex("00100001"), bytes.fromhex("00002000")
    )
    results = tuple(
        resolve_obd(item, evidence) for item in registry.for_protocol(Protocol.OBD)
    )
    assert tuple(item.definition for item in results) == definitions
    supported = {
        item.definition.address
        for item in results
        if item.status is CapabilityStatus.SUPPORTED
    }
    assert supported == {12, 51}
    assert all(
        result.definition is original
        for result, original in zip(results, definitions, strict=True)
    )


def test_session_isolation_and_reasons() -> None:
    definition = parameter(51, 1)
    evidence = (
        None,
        ObdCapabilityEvidence(bytes(4)),
        ObdCapabilityEvidence(bytes.fromhex("00000001")),
        ObdCapabilityEvidence(bytes.fromhex("00000001"), bytes(4)),
        ObdCapabilityEvidence(bytes.fromhex("00000001"), bytes.fromhex("00002000")),
    )
    results = tuple(resolve_obd(definition, item) for item in evidence)
    assert tuple(item.status for item in results) == (
        CapabilityStatus.UNKNOWN,
        CapabilityStatus.UNSUPPORTED,
        CapabilityStatus.UNKNOWN,
        CapabilityStatus.UNSUPPORTED,
        CapabilityStatus.SUPPORTED,
    )
    assert len({item.reason for item in results}) == len(results)
    assert (
        tuple(resolve_obd(definition, item) for item in reversed(evidence))
        == results[::-1]
    )


def test_immutable_result() -> None:
    definition = parameter(12, 2)
    evidence = ObdCapabilityEvidence(bytes.fromhex("00100000"))
    result = resolve_obd(definition, evidence)
    with pytest.raises(FrozenInstanceError):
        result.status = CapabilityStatus.UNKNOWN  # type: ignore[misc]
    assert result.definition is definition
    assert evidence.first == bytes.fromhex("00100000")
    assert resolve_obd(definition, evidence) == result
