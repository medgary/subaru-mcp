"""Additional acceptance checks for catalog isolation and delegation."""

from dataclasses import FrozenInstanceError, replace
from unittest.mock import patch

import pytest

from subaru_mcp.obd.evidence import ObdCapabilityEvidence
from subaru_mcp.registry.capability import CapabilityStatus, ResolvedParameter
from subaru_mcp.registry.model import (
    ParameterDefinition,
    ParameterRegistry,
    Priority,
    Protocol,
)
from subaru_mcp.registry.resolved_catalog import (
    ResolvedParameterCatalog,
    resolve_registry,
)
from subaru_mcp.ssm.codec import EcuIdentity


def definition(parameter_id):
    return ParameterDefinition(
        parameter_id,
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
    )


def entry(parameter_id, status=CapabilityStatus.SUPPORTED):
    return ResolvedParameter(definition(parameter_id), status, "synthetic evidence")


def test_public_snapshot_immutable():
    item = entry("rpm")
    catalog = ResolvedParameterCatalog([item])
    with pytest.raises(TypeError):
        catalog.parameters()[0] = entry("other")
    with pytest.raises(FrozenInstanceError):
        item.reason = "changed"
    assert catalog.get("rpm") is item


def test_source_replacement_isolated():
    item = entry("rpm")
    source = [item]
    catalog = ResolvedParameterCatalog(source)
    source[0] = entry("other")
    assert catalog.parameters() == (item,)


def test_duplicate_different_status():
    item = entry("rpm")
    with pytest.raises(ValueError):
        ResolvedParameterCatalog([item, replace(item, status=CapabilityStatus.UNKNOWN)])


def test_filter_order_and_identity():
    items = (entry("z"), entry("a", CapabilityStatus.UNKNOWN), entry("b"))
    catalog = ResolvedParameterCatalog(items)
    assert catalog.for_protocol(Protocol.OBD) == items
    assert catalog.for_priority(Priority.CRITICAL) == items
    assert catalog.supported() == (items[0], items[2])
    assert catalog.supported()[1] is items[2]


@pytest.mark.parametrize(
    "status", [CapabilityStatus.UNKNOWN, CapabilityStatus.UNSUPPORTED]
)
def test_no_automatic_candidates(status):
    assert ResolvedParameterCatalog([entry("rpm", status)]).supported() == ()


def test_aliases_preserved():
    registry = ParameterRegistry([definition("rpm"), definition("engine_speed")])
    catalog = resolve_registry(
        registry, obd_evidence=ObdCapabilityEvidence(b"\x00\x10\x00\x00")
    )
    assert tuple(p.definition.id for p in catalog.supported()) == (
        "rpm",
        "engine_speed",
    )


def test_no_cache_and_reason_preservation():
    d = definition("rpm")
    registry = ParameterRegistry([d])
    evidence = ObdCapabilityEvidence(bytes(4))
    first = ResolvedParameter(d, CapabilityStatus.UNKNOWN, "first reason")
    second = ResolvedParameter(d, CapabilityStatus.UNSUPPORTED, "second reason")
    with patch(
        "subaru_mcp.registry.resolved_catalog.resolve_obd", side_effect=[first, second]
    ) as resolver:
        a = resolve_registry(registry, obd_evidence=evidence)
        b = resolve_registry(registry, obd_evidence=evidence)
    assert resolver.call_count == 2
    resolver.assert_called_with(d, evidence)
    assert a.get("rpm") is first
    assert b.get("rpm") is second


def test_unrelated_identity_does_not_change_obd():
    registry = ParameterRegistry([definition("rpm")])
    evidence = ObdCapabilityEvidence(bytes(4))
    a = resolve_registry(registry, obd_evidence=evidence)
    b = resolve_registry(
        registry, ssm_identity=EcuIdentity(b"123", b"ABCDE", b""), obd_evidence=evidence
    )
    assert a.parameters() == b.parameters()


def test_empty_filters():
    catalog = ResolvedParameterCatalog()
    assert catalog.for_status(CapabilityStatus.UNKNOWN) == ()
    assert catalog.for_protocol(Protocol.SSM) == ()
    assert catalog.for_priority(Priority.LOW) == ()
