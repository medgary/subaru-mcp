"""The two wide entries, their spans, and the conversions behind them."""

from dataclasses import replace

import pytest

import subaru_mcp.hardware_qa02.catalog as catalog_module
from subaru_mcp.hardware_qa02.catalog import (
    GROUP_BY_ID,
    GROUP_DEFINITIONS,
    TRUSTED_DEFINITIONS,
    CatalogError,
    _spans,
    convert_value,
    validate_definition_set,
)
from subaru_mcp.hardware_qa03b.runner import ProbeError, definitions_for, period_for
from subaru_mcp.registry.mapping import RomRaiderMappingError, convert_u16
from subaru_mcp.registry.model import (
    Capability,
    ParameterDefinition,
    Priority,
    Protocol,
)
from subaru_mcp.ssm.values import assemble, expand_addresses


def test_the_group_catalog_is_the_eight_plus_two_wide_entries() -> None:
    assert len(TRUSTED_DEFINITIONS) == 8
    assert len(GROUP_DEFINITIONS) == 10
    wide = [item for item in GROUP_DEFINITIONS if item.byte_length == 2]
    assert [item.id for item in wide] == ["p8", "p12"]
    # The eight QA-02 entries keep their single-byte width untouched.
    assert all(item.byte_length == 1 for item in TRUSTED_DEFINITIONS)


def test_engine_speed_is_the_approved_pair() -> None:
    item = GROUP_BY_ID["p8"]
    assert (item.address, item.byte_length) == (0x00000E, 2)
    assert item.name == "Engine Speed"
    assert item.unit == "rpm"
    assert item.conversion == "rpm_quarter"
    assert item.capability == Capability(8, 0)
    assert item.protocol is Protocol.SSM
    assert item.priority is Priority.HIGH


def test_mass_airflow_is_the_approved_pair() -> None:
    item = GROUP_BY_ID["p12"]
    assert (item.address, item.byte_length) == (0x000013, 2)
    assert item.name == "Mass Airflow"
    assert item.unit == "g/s"
    assert item.conversion == "maf_gs"
    assert item.capability == Capability(9, 4)


def test_a_parameter_is_asked_for_by_identifier() -> None:
    definitions = definitions_for(["p8", "p12"])
    assert [item.id for item in definitions] == ["p8", "p12"]
    assert expand_addresses(definitions) == (0x0E, 0x0F, 0x13, 0x14)


def test_the_pair_sets_the_period() -> None:
    assert period_for(len(expand_addresses(definitions_for(["p8"])))) == 300
    assert period_for(len(expand_addresses(definitions_for(["p8", "p12"])))) == 450


@pytest.mark.parametrize("parameter_id", ["p14", "P8", "0x00000E", ""])
def test_a_parameter_outside_the_approved_set_is_refused(parameter_id: str) -> None:
    with pytest.raises(ProbeError):
        definitions_for([parameter_id])


def test_the_group_catalog_has_no_overlapping_spans() -> None:
    assert validate_definition_set(GROUP_DEFINITIONS) == GROUP_DEFINITIONS


def test_a_span_may_not_share_a_byte_with_another_entry() -> None:
    neighbour = replace(GROUP_BY_ID["p1"], address=0x00000F)
    with pytest.raises(CatalogError, match="Overlapping catalog entries"):
        _spans((GROUP_BY_ID["p8"], neighbour))


def test_the_span_scan_inside_the_validator_is_alive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The trusted table is a constant and is proven non-overlapping at import, so
    # the per-call scan can never fire on it: dropping the call is an equivalent
    # mutant on the real catalogue. Patch the table with an overlapping pair to
    # show the scan itself still refuses, so the second barrier is not dead code
    # nobody has ever seen work.
    neighbour = replace(GROUP_BY_ID["p1"], id="p9", address=0x00000F)
    patched = dict(GROUP_BY_ID)
    patched["p9"] = neighbour
    monkeypatch.setattr(catalog_module, "GROUP_BY_ID", patched)
    with pytest.raises(CatalogError, match="Overlapping catalog entries"):
        validate_definition_set((GROUP_BY_ID["p8"], neighbour))


def test_a_substituted_definition_is_refused() -> None:
    # A valid definition that is simply not the catalogued one.
    substituted = replace(GROUP_BY_ID["p8"], address=0x000010)
    with pytest.raises(CatalogError):
        validate_definition_set((substituted,))


def test_a_duplicate_entry_is_refused() -> None:
    # The message matters: without it this check and the span check below are
    # equivalent mutants, and a review cannot tell whether either is alive.
    with pytest.raises(CatalogError, match="Duplicate catalog entry"):
        validate_definition_set((GROUP_BY_ID["p8"], GROUP_BY_ID["p8"]))


def test_a_duplicate_span_is_reported_as_overlap_not_as_a_copy() -> None:
    # Two catalogue entries cannot share a byte; the first address is different
    # here, so only the span rule can catch it.
    shifted = replace(GROUP_BY_ID["p12"], address=0x000014)
    with pytest.raises(CatalogError, match="Overlapping catalog entries"):
        _spans((GROUP_BY_ID["p12"], shifted))


def test_the_value_is_read_high_byte_first() -> None:
    definitions = definitions_for(["p8", "p12"])
    values = assemble(
        definitions, (0x0E, 0x0F, 0x13, 0x14), bytes((0x0B, 0xB8, 0x01, 0x3E))
    )
    assert [item.value for item in values] == [0x0BB8, 0x013E]
    assert [item.byte_length for item in values] == [2, 2]
    # The same bytes the other way round would read 0xB80B: not 3000 rpm.
    swapped = assemble(
        definitions, (0x0E, 0x0F, 0x13, 0x14), bytes((0xB8, 0x0B, 0x3E, 0x01))
    )
    assert [item.value for item in swapped] == [0xB80B, 0x3E01]


def test_the_approved_conversions() -> None:
    # rpm is the raw pair divided by four: 12000 counts, 3000 rpm.
    assert convert_value(GROUP_BY_ID["p8"], 12000) == 3000.0
    assert convert_value(GROUP_BY_ID["p8"], 0x0BB8) == 750.0
    # Airflow is the raw pair divided by a hundred, as the catalog states.
    assert convert_value(GROUP_BY_ID["p12"], 0x013E) == pytest.approx(3.18)
    assert convert_u16("rpm_quarter", 12000) == 3000.0
    assert convert_u16("maf_gs", 637) == 6.37


@pytest.mark.parametrize("raw", [-1, 0x10000, 1.0, "3000", True])
def test_a_raw_value_outside_sixteen_bits_is_refused(raw: object) -> None:
    with pytest.raises(RomRaiderMappingError):
        convert_u16("rpm_quarter", raw)  # type: ignore[arg-type]


def test_an_unknown_wide_conversion_is_refused() -> None:
    with pytest.raises(RomRaiderMappingError):
        convert_u16("percent_u8", 100)


def test_an_unsigned_byte_conversion_cannot_widen() -> None:
    with pytest.raises(ValueError):
        ParameterDefinition(
            id="p99",
            name="Widened load",
            description="Widened load",
            protocol=Protocol.SSM,
            address=0x000007,
            byte_length=2,
            capability=Capability(8, 7),
            unit="%",
            conversion="percent_u8",
            priority=Priority.HIGH,
            target_hz=2.0,
            source="test",
        )


def test_a_wide_conversion_cannot_narrow() -> None:
    with pytest.raises(ValueError):
        ParameterDefinition(
            id="p99",
            name="Narrowed speed",
            description="Narrowed speed",
            protocol=Protocol.SSM,
            address=0x00000E,
            byte_length=1,
            capability=Capability(8, 0),
            unit="rpm",
            conversion="rpm_quarter",
            priority=Priority.HIGH,
            target_hz=2.0,
            source="test",
        )
