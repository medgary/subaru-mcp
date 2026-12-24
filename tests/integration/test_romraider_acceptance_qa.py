"""Final synthetic import acceptance; no external definitions required."""

import hashlib

import pytest

from subaru_mcp.registry.mapping import (
    RomRaiderMappingError,
    convert_u8,
    map_romraider,
)
from subaru_mcp.registry.romraider import RomRaiderParseError, parse_romraider


def xml(expression="x"):
    return (
        '<logger><protocols><protocol id="SSM"><parameters>'
        '<parameter id="P70" name="Synthetic roughness" ecubyteindex="55" ecubit="4">'
        "<address>0x0000D9</address><conversions>"
        f'<conversion units="misfire count" expr="{expression}"/>'
        "</conversions></parameter></parameters></protocol></protocols></logger>"
    ).encode()


def test_import_provenance_exact_bytes():
    data = b"\xef\xbb\xbf" + xml()
    records = parse_romraider(data, source="local.xml")
    result = map_romraider(records, selections=[("P70", "misfire count")])
    definition = result.get("p70")
    assert (
        definition.source
        == f"local.xml sha256={hashlib.sha256(data).hexdigest()} id=P70"
    )
    assert definition.capability is not None
    assert (definition.capability.byte_index, definition.capability.bit) == (55, 4)
    assert (
        result.definitions()
        == map_romraider(records, selections=[("P70", "misfire count")]).definitions()
    )


@pytest.mark.parametrize("expression", ["x+1", "x*2", '__import__("os")'])
def test_import_rejects_unapproved_formula(expression):
    data = xml(expression.replace('"', "&quot;"))
    records = parse_romraider(data, source="synthetic.xml")
    with pytest.raises(RomRaiderMappingError):
        map_romraider(records, selections=[("P70", "misfire count")])


def test_import_rejects_entity_declaration():
    data = b'<!DOCTYPE logger [<!ENTITY injected "x">]>' + xml("&injected;")
    with pytest.raises(RomRaiderParseError):
        parse_romraider(data, source="synthetic.xml")


@pytest.mark.parametrize(
    ("conversion", "low", "high"),
    [
        ("identity", 0, 255),
        ("percent_u8", 0, 100),
        ("temperature_offset_40", -40, 215),
        ("signed_percent_u8", -100, 99.21875),
    ],
)
def test_conversion_boundaries(conversion, low, high):
    assert convert_u8(conversion, 0) == low
    assert convert_u8(conversion, 255) == high
