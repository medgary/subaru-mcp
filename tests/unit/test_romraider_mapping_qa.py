from dataclasses import replace

import pytest

from subaru_mcp.registry.mapping import RomRaiderMappingError, map_romraider
from subaru_mcp.registry.model import Capability
from subaru_mcp.registry.romraider import parse_romraider


def records():
    return parse_romraider(
        b'<logger><protocols><protocol id="SSM"><parameters>'
        b'<parameter id="P70" name="Cylinder four" ecubyteindex="55" ecubit="4">'
        b'<address>0xD9</address><conversions><conversion units="misfire count" expr="x"/>'
        b"</conversions></parameter></parameters></protocol></protocols></logger>",
        source="fixture.xml",
    )


def test_provenance_and_capability():
    source = records()
    selection = [("P70", "misfire count")]
    first = map_romraider(iter(source), selections=iter(selection)).get("p70")
    assert first.capability == Capability(55, 4)
    assert first.source == f"fixture.xml sha256={source[0].sha256} id=P70"
    assert first == map_romraider(source, selections=selection).get("p70")


@pytest.mark.parametrize(
    "selection", [None, "P70", ("P70",), ([], "misfire count"), ("P70", None)]
)
def test_malformed_selection(selection):
    with pytest.raises(RomRaiderMappingError):
        map_romraider(records(), selections=[selection])


@pytest.mark.parametrize(
    "changes",
    [
        {"id": []},
        {"addresses": (None,)},
        {"addresses": None},
        {"conversions": (None,)},
        {"conversions": None},
        {"sha256": "bad"},
        {"source": " "},
    ],
)
def test_malformed_record(changes):
    with pytest.raises(RomRaiderMappingError):
        map_romraider(
            [replace(records()[0], **changes)], selections=[("P70", "misfire count")]
        )


def test_duplicate_source():
    with pytest.raises(RomRaiderMappingError):
        map_romraider(records() * 2, selections=[])


def test_empty_selection():
    assert map_romraider(records(), selections=[]).definitions() == ()
