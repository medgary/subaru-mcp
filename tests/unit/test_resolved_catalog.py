"""RED acceptance tests for resolved catalog contracts."""

import pytest

from subaru_mcp.obd.evidence import ObdCapabilityEvidence
from subaru_mcp.registry.capability import CapabilityStatus, ResolvedParameter
from subaru_mcp.registry.model import (
    Capability,
    ParameterDefinition,
    ParameterRegistry,
    Priority,
    Protocol,
)
from subaru_mcp.registry.obd_resolver import resolve_obd
from subaru_mcp.registry.resolved_catalog import (
    ResolvedParameterCatalog,
    resolve_registry,
)
from subaru_mcp.registry.ssm_resolver import resolve_ssm
from subaru_mcp.ssm.codec import EcuIdentity


def definitions():
    return (
        ParameterDefinition(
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
            10,
            "synthetic",
        ),
        ParameterDefinition(
            "rpm",
            "RPM",
            "",
            Protocol.OBD,
            12,
            2,
            "rpm",
            "obd_pid",
            None,
            Priority.CRITICAL,
            10,
            "synthetic",
        ),
        ParameterDefinition(
            "baro",
            "Baro",
            "",
            Protocol.OBD,
            51,
            1,
            "kPa",
            "obd_pid",
            None,
            Priority.NORMAL,
            2,
            "synthetic",
        ),
    )


def entries():
    return tuple(
        ResolvedParameter(d, s, "test evidence")
        for d, s in zip(definitions(), CapabilityStatus, strict=True)
    )


def test_empty():
    catalog = ResolvedParameterCatalog()
    assert catalog.parameters() == catalog.supported() == ()


def test_snapshot():
    original = entries()
    source = list(original)
    catalog = ResolvedParameterCatalog(source)
    source.clear()
    assert catalog.parameters() == original
    assert catalog.get("p70") is original[0]


def test_generator():
    original = entries()
    assert ResolvedParameterCatalog(iter(original)).parameters() == original


def test_duplicate():
    item = entries()[0]
    with pytest.raises(ValueError):
        ResolvedParameterCatalog([item, item])


@pytest.mark.parametrize("invalid", [None, 1, "rpm", {}])
def test_invalid_entry(invalid):
    with pytest.raises(ValueError):
        ResolvedParameterCatalog([invalid])


def test_missing_id():
    with pytest.raises(KeyError):
        ResolvedParameterCatalog(entries()).get("missing")


@pytest.mark.parametrize("status", list(CapabilityStatus))
def test_status(status):
    original = entries()
    assert ResolvedParameterCatalog(original).for_status(status) == tuple(
        x for x in original if x.status is status
    )


@pytest.mark.parametrize("protocol", list(Protocol))
def test_protocol(protocol):
    original = entries()
    assert ResolvedParameterCatalog(original).for_protocol(protocol) == tuple(
        x for x in original if x.definition.protocol is protocol
    )


@pytest.mark.parametrize("priority", list(Priority))
def test_priority(priority):
    original = entries()
    assert ResolvedParameterCatalog(original).for_priority(priority) == tuple(
        x for x in original if x.definition.priority is priority
    )


@pytest.mark.parametrize(
    "method,value",
    [
        ("for_status", "supported"),
        ("for_protocol", "ssm"),
        ("for_priority", "critical"),
        ("for_status", None),
        ("for_protocol", 1),
        ("for_priority", True),
    ],
)
def test_invalid_filter(method, value):
    with pytest.raises(ValueError):
        getattr(ResolvedParameterCatalog(entries()), method)(value)


def test_supported():
    original = entries()
    assert ResolvedParameterCatalog(original).supported() == (original[0],)


@pytest.mark.parametrize(
    "identity",
    [
        None,
        EcuIdentity(b"123", b"ABCDE", bytes(47) + b"\x10"),
        EcuIdentity(b"123", b"ABCDE", bytes(48)),
    ],
)
@pytest.mark.parametrize(
    "evidence",
    [
        None,
        ObdCapabilityEvidence(b"\x00\x10\x00\x01", b"\x00\x00\x20\x00"),
        ObdCapabilityEvidence(bytes(4)),
        ObdCapabilityEvidence(b"\x00\x10\x00\x01"),
    ],
)
def test_resolve_registry(identity, evidence):
    defs = definitions()
    catalog = resolve_registry(
        ParameterRegistry(defs), ssm_identity=identity, obd_evidence=evidence
    )
    expected = (
        resolve_ssm(defs[0], identity),
        *(resolve_obd(d, evidence) for d in defs[1:]),
    )
    assert catalog.parameters() == expected
    assert all(
        item.definition is definition
        for item, definition in zip(catalog.parameters(), defs, strict=True)
    )


def test_empty_registry():
    assert resolve_registry(ParameterRegistry()).parameters() == ()


def test_invalid_registry():
    with pytest.raises(ValueError):
        resolve_registry(None)


@pytest.mark.parametrize(
    "kwargs", [{"ssm_identity": "invalid"}, {"obd_evidence": "invalid"}]
)
def test_invalid_evidence(kwargs):
    with pytest.raises(ValueError):
        resolve_registry(ParameterRegistry(), **kwargs)


def test_independent_snapshots():
    registry = ParameterRegistry(definitions())
    first = resolve_registry(registry)
    second = resolve_registry(registry, obd_evidence=ObdCapabilityEvidence(bytes(4)))
    assert all(x.status is CapabilityStatus.UNKNOWN for x in first.parameters())
    assert second.get("rpm").status is CapabilityStatus.UNSUPPORTED
    assert first.get("rpm").status is CapabilityStatus.UNKNOWN
