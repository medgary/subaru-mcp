from dataclasses import replace
from fractions import Fraction

import pytest

from subaru_mcp.registry.capability import CapabilityStatus, ResolvedParameter
from subaru_mcp.registry.model import (
    Capability,
    ParameterDefinition,
    Priority,
    Protocol,
)
from subaru_mcp.registry.resolved_catalog import ResolvedParameterCatalog
from subaru_mcp.scheduler.model import PollingTask, build_schedule, period_ns


def entry(parameter_id="p70", **changes):
    definition = ParameterDefinition(
        parameter_id,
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
    )
    return ResolvedParameter(
        replace(definition, **changes), CapabilityStatus.SUPPORTED, "set"
    )


@pytest.mark.parametrize("hz", [0.1, 7.3, 5e-324, 1e-300, 999999999.9999999])
def test_exact_ceiling(hz):
    exact = Fraction(10**9) / Fraction(hz)
    result = period_ns(hz)
    assert result - 1 < exact <= result


def test_huge_integer_frequency_rejected():
    with pytest.raises(ValueError):
        period_ns(10**400)


def test_large_monotonic_start_and_repeatability():
    parameter = entry()
    catalog = ResolvedParameterCatalog([parameter])
    start = 10**30
    first = build_schedule(catalog, protocol=Protocol.SSM, start_ns=start)
    second = build_schedule(catalog, protocol=Protocol.SSM, start_ns=start)
    assert first == second == (PollingTask(parameter, 100000000, start),)
    assert first[0].parameter is parameter
    assert (
        build_schedule(catalog, protocol=Protocol.SSM, start_ns=0)[0].next_due_ns == 0
    )
    assert first[0].next_due_ns == start


@pytest.mark.parametrize(
    "status", [CapabilityStatus.UNKNOWN, CapabilityStatus.UNSUPPORTED]
)
def test_excluded_multibyte_does_not_block_schedule(status):
    excluded = replace(entry("excluded", byte_length=2), status=status)
    valid = entry()
    catalog = ResolvedParameterCatalog([excluded, valid])
    assert build_schedule(catalog, protocol=Protocol.SSM, start_ns=0) == (
        PollingTask(valid, 100000000, 0),
    )


def test_other_protocol_ignores_multibyte_ssm():
    catalog = ResolvedParameterCatalog([entry(byte_length=2)])
    assert build_schedule(catalog, protocol=Protocol.OBD, start_ns=0) == ()


def test_invalid_selected_entry_does_not_mutate_catalog():
    valid = entry()
    invalid = entry("invalid", byte_length=2)
    catalog = ResolvedParameterCatalog([valid, invalid])
    with pytest.raises(ValueError):
        build_schedule(catalog, protocol=Protocol.SSM, start_ns=0)
    assert catalog.parameters() == (valid, invalid)
