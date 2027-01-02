"""The affine model checked against the reference it replaces.

The catalogue no longer picks between six named formulas; it carries one pair
`a*x + b` and one unit. `convert_u8` and `convert_u16` stay in the product as the
reference, and here they are compared with the pairs over the whole domain of every
approved width - not on three sample points - so a wrong `a` or a swapped `a`/`b`
cannot survive.
"""

import dataclasses

import pytest

from subaru_mcp.hardware_qa02.catalog import GROUP_BY_ID, TRUSTED_BY_ID, convert_value
from subaru_mcp.registry.affine import compile_affine
from subaru_mcp.registry.conversion import (
    APPROVED_CONVERSIONS,
    CATALOG_WIDTHS,
    CONVERSION_WIDTHS,
    UnknownConversionError,
    affine_of,
    convert_by_pair,
    validate_catalog_conversion,
    widths_of,
)
from subaru_mcp.registry.mapping import convert_u8, convert_u16
from subaru_mcp.registry.model import (
    Capability,
    ParameterDefinition,
    Priority,
    Protocol,
)

BYTE_DOMAIN = range(256)
WIDE_DOMAIN = range(0x10000)


def _definition(**changes: object) -> ParameterDefinition:
    base = ParameterDefinition(
        id="p70",
        name="Roughness Cylinder #4",
        description="Roughness Cylinder #4",
        protocol=Protocol.SSM,
        address=0xD9,
        byte_length=1,
        unit="count",
        conversion="identity",
        capability=Capability(55, 4),
        priority=Priority.CRITICAL,
        target_hz=10.0,
        source="test",
    )
    return dataclasses.replace(base, **changes)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "conversion", ["identity", "percent_u8", "temperature_offset_40"]
)
def test_a_one_byte_pair_reproduces_the_reference_everywhere(conversion: str) -> None:
    pair = affine_of(conversion)
    for raw in BYTE_DOMAIN:
        assert float(pair.apply(raw)) == convert_u8(conversion, raw)


def test_a_signed_pair_reproduces_the_reference_everywhere() -> None:
    pair = affine_of("signed_percent_u8")
    for raw in BYTE_DOMAIN:
        assert float(pair.apply(raw)) == convert_u8("signed_percent_u8", raw)


@pytest.mark.parametrize("conversion", ["rpm_quarter", "maf_gs"])
def test_a_two_byte_pair_reproduces_the_reference_everywhere(conversion: str) -> None:
    pair = affine_of(conversion)
    for raw in WIDE_DOMAIN:
        assert float(pair.apply(raw)) == convert_u16(conversion, raw)


@pytest.mark.parametrize(
    ("expression", "conversion"),
    [
        ("x", "identity"),
        ("x*100/255", "percent_u8"),
        ("x-40", "temperature_offset_40"),
        ("(x-128)*100/128", "signed_percent_u8"),
        ("x/4", "rpm_quarter"),
        ("x/100", "maf_gs"),
    ],
)
def test_every_approved_pair_is_the_expression_the_file_carries(
    expression: str, conversion: str
) -> None:
    """The file's own text, compiled, must land exactly on the approved pair."""
    assert compile_affine(expression) == affine_of(conversion)


def test_the_table_holds_exactly_the_approved_names() -> None:
    assert set(APPROVED_CONVERSIONS) == {
        "identity",
        "percent_u8",
        "temperature_offset_40",
        "signed_percent_u8",
        "rpm_quarter",
        "maf_gs",
    }


# The eight QA-02 records on points that QA-02 itself reported: idle roughness is a
# count, load is a percentage of 255, coolant is offset by 40, the two trims are
# signed around 128, engine speed is a quarter of a sixteen-bit value, airflow is
# hundredths of a gram per second.
QA02_REFERENCES = (
    ("p70", 0, 0.0),
    ("p70", 200, 200.0),
    ("p63", 255, 255.0),
    ("p1", 0, 0.0),
    ("p1", 128, 50.19607843137255),
    ("p1", 255, 100.0),
    ("p2", 0, -40.0),
    ("p2", 88, 48.0),
    ("p2", 255, 215.0),
    ("p3", 0, -100.0),
    ("p3", 128, 0.0),
    ("p4", 255, 99.21875),
)


@pytest.mark.parametrize(("identifier", "raw", "expected"), QA02_REFERENCES)
def test_the_eight_records_keep_the_values_they_were_accepted_with(
    identifier: str, raw: int, expected: float
) -> None:
    definition = GROUP_BY_ID[identifier]
    assert convert_value(definition, raw) == expected
    pair = definition.affine
    assert pair is not None
    assert float(pair.apply(raw)) == expected


@pytest.mark.parametrize(
    ("identifier", "raw", "expected"),
    [
        ("p8", 0, 0.0),
        ("p8", 3123, 780.75),
        ("p8", 0xFFFF, 16383.75),
        ("p12", 0, 0.0),
        ("p12", 637, 6.37),
        ("p12", 0xFFFF, 655.35),
    ],
)
def test_the_two_wide_records_keep_the_values_they_were_accepted_with(
    identifier: str, raw: int, expected: float
) -> None:
    definition = GROUP_BY_ID[identifier]
    assert convert_value(definition, raw) == expected
    pair = definition.affine
    assert pair is not None
    assert float(pair.apply(raw)) == expected


def test_every_trusted_record_agrees_with_its_pair_over_its_own_width() -> None:
    for definition in TRUSTED_BY_ID.values():
        pair = definition.affine
        assert pair is not None
        domain = BYTE_DOMAIN if definition.byte_length == 1 else WIDE_DOMAIN
        for raw in domain:
            assert float(pair.apply(raw)) == convert_value(definition, raw)


def test_an_unknown_conversion_is_refused_rather_than_approximated() -> None:
    with pytest.raises(UnknownConversionError):
        affine_of("x*2")
    with pytest.raises(UnknownConversionError):
        affine_of("percent")
    with pytest.raises(UnknownConversionError):
        affine_of(None)  # type: ignore[arg-type]
    with pytest.raises(UnknownConversionError):
        convert_by_pair("identity_x", 1)


def test_the_model_refuses_a_conversion_outside_the_table() -> None:
    with pytest.raises(ValueError, match="Invalid SSM conversion"):
        _definition(conversion="eval(x)")


def test_the_model_refuses_a_width_the_conversion_was_not_approved_for() -> None:
    with pytest.raises(ValueError, match="width"):
        _definition(conversion="percent_u8", byte_length=2)
    with pytest.raises(ValueError, match="width"):
        _definition(conversion="maf_gs", byte_length=1)


def test_widths_come_from_one_table() -> None:
    assert widths_of("percent_u8") == (1,)
    assert widths_of("rpm_quarter") == (2,)
    assert widths_of("identity") == ()
    assert set(CONVERSION_WIDTHS) == set(APPROVED_CONVERSIONS) - {"identity"}


@pytest.mark.parametrize(
    ("conversion", "unit", "byte_length"),
    [
        ("percent_u8", "", 1),
        ("percent_u8", "   ", 1),
        ("percent_u8", "%", 3),
        ("percent_u8", "%", 0),
        ("maf_gs", "g/s", 1),
        ("identity", "count", 1),
        ("identity", "count", 2),
        ("rpm_quarter", "rpm", 2),
    ],
)
def test_a_catalogue_entry_is_checked_for_unit_and_width(
    conversion: str, unit: str, byte_length: int
) -> None:
    rejected = (
        not unit.strip()
        or byte_length not in CATALOG_WIDTHS
        or (widths_of(conversion) and byte_length not in widths_of(conversion))
    )
    if rejected:
        with pytest.raises(UnknownConversionError):
            validate_catalog_conversion(conversion, unit, byte_length)
    else:
        validate_catalog_conversion(conversion, unit, byte_length)


def test_a_pair_is_none_for_a_pid_and_exact_for_a_ssm_reading() -> None:
    pid = _definition(
        protocol=Protocol.OBD,
        address=0x0C,
        byte_length=2,
        unit="rpm",
        conversion="obd_pid",
        capability=None,
    )
    assert pid.affine is None
    assert _definition().affine == affine_of("identity")
