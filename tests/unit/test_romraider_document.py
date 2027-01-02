"""The document view of the parser: computed, switches and what must not break.

`parse_romraider` used to skip computed parameters silently, and its callers
never looked inside them. Naming those parameters for the catalogue is new, and
it must not turn a file that parses today into an error tomorrow.
"""

import hashlib

import pytest

from subaru_mcp.registry.romraider import (
    RomRaiderParseError,
    parse_romraider,
    parse_romraider_document,
)

PARAM = (
    '<parameter id="P70" name="Example" ecubyteindex="55" ecubit="4">'
    '<address>0xD9</address><conversions><conversion units="count" expr="x"/>'
    "</conversions></parameter>"
)


def _document(body: str, *, switches: str = "") -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<logger version="370"><protocols><protocol id="SSM">'
        f"<parameters>{body}</parameters>{switches}"
        '<ecuparams><ecuparam id="E1"/><ecuparam id="E2"/></ecuparams>'
        "</protocol></protocols></logger>"
    ).encode()


def _sha(xml: bytes) -> str:
    return hashlib.sha256(xml).hexdigest()


def test_a_computed_parameter_is_not_looked_inside_by_the_old_call() -> None:
    derived = '<parameter id="P99"><depends><ref>P70</ref></depends></parameter>'
    assert len(parse_romraider(_document(PARAM + derived), source="qa.xml")) == 1


def test_a_computed_parameter_is_named_for_the_catalogue() -> None:
    derived = (
        '<parameter id="P99" name="Derived" target="1">'
        "<depends><ref>P70</ref></depends></parameter>"
    )
    document = parse_romraider_document(_document(PARAM + derived), source="qa.xml")
    assert [item.id for item in document.computed] == ["P99"]
    assert document.computed[0].depends == ("P70",)
    assert document.computed[0].name == "Derived"


@pytest.mark.parametrize(
    "reference",
    ['<ref parameter="P8"/>', "<ref>P8</ref>"],
)
def test_a_reference_is_accepted_in_both_shapes(reference: str) -> None:
    derived = (
        f'<parameter id="P200" name="Load"><depends>{reference}</depends></parameter>'
    )
    document = parse_romraider_document(_document(PARAM + derived), source="qa.xml")
    assert document.computed[0].depends == ("P8",)


def test_an_empty_reference_does_not_fail_the_readable_parameters() -> None:
    derived = '<parameter id="P201"><depends><ref/></depends></parameter>'
    document = parse_romraider_document(_document(PARAM + derived), source="qa.xml")
    assert len(document.parameters) == 1
    assert document.computed[0].depends == ()


def test_several_switch_sections_are_read_instead_of_refused() -> None:
    first = (
        '<switches><switch id="S1" name="One" byte="0x000061" bit="6"'
        ' ecubyteindex="19" target="1"/></switches>'
    )
    second = (
        '<switches><switch id="S2" name="Two" byte="0x000062" bit="5"'
        ' ecubyteindex="19" target="1"/></switches>'
    )
    document = parse_romraider_document(
        _document(PARAM, switches=first + second), source="qa.xml"
    )
    assert [item.id for item in document.switches] == ["S1", "S2"]


def test_extended_parameters_are_counted_and_never_parsed() -> None:
    xml = _document(PARAM)
    document = parse_romraider_document(xml, source="qa.xml")
    assert document.ecuparam_count == 2
    assert document.sha256 == _sha(xml)
    assert document.version == "370"


def test_a_switch_without_its_own_bit_is_refused() -> None:
    broken = (
        '<switches><switch id="S1" name="One" byte="0x000061"'
        ' ecubyteindex="19"/></switches>'
    )
    with pytest.raises(RomRaiderParseError):
        parse_romraider_document(_document(PARAM, switches=broken), source="qa.xml")
