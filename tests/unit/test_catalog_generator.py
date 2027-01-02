"""The catalogue generator: what it keeps, what it refuses, and how it repeats."""

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from subaru_mcp.catalog import generated
from subaru_mcp.catalog.generated_model import ExclusionReason
from subaru_mcp.catalog.generator import (
    GENERATED_MODULE,
    PINNED_SHA256,
    CatalogSourceError,
    build_catalog,
    render_module,
)
from subaru_mcp.registry.model import ENGINE_TARGETS

ROOT = Path(__file__).resolve().parents[2]


def _pinned_path() -> Path | None:
    """The definition file is not in Git: the test runs where somebody has it."""
    raw = os.environ.get("SUBARU_ROMRAIDER_XML")
    if not raw:
        return None
    path = Path(raw)
    return path if path.is_file() else None


PINNED = _pinned_path()
needs_source = pytest.mark.skipif(
    PINNED is None,
    reason="set SUBARU_ROMRAIDER_XML to the pinned definition file",
)


def _parameter(
    identifier: str,
    *,
    name: str = "Speed",
    target: str | None = "1",
    addresses: str = "<address>0x00000E</address>",
    conversions: str = '<conversion units="rpm" expr="x/4"/>',
    ecubyteindex: str = "8",
    ecubit: str = "0",
) -> str:
    target_attr = "" if target is None else f' target="{target}"'
    return (
        f'<parameter id="{identifier}" name="{name}" desc="{identifier}"'
        f' ecubyteindex="{ecubyteindex}" ecubit="{ecubit}"{target_attr}>'
        f"{addresses}<conversions>{conversions}</conversions></parameter>"
    )


def _document(parameters: str = "", switches: str = "", computed: str = "") -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<logger version="370"><protocols><protocol id="SSM">'
        f"<parameters>{parameters}{computed}</parameters>"
        f"<switches>{switches}</switches>"
        '<ecuparams><ecuparam id="E1"/></ecuparams>'
        "</protocol></protocols></logger>"
    ).encode()


def _computed(identifier: str, depends: str) -> str:
    refs = "".join(f'<ref parameter="{ref}"/>' for ref in depends.split(","))
    return (
        f'<parameter id="{identifier}" name="{identifier}" desc="" target="1">'
        f"<depends>{refs}</depends>"
        '<conversions><conversion units="g/rev" expr="(P12*60)/P8"/></conversions>'
        "</parameter>"
    )


def _build(xml: bytes):
    return build_catalog(
        xml,
        expected_sha256=hashlib.sha256(xml).hexdigest(),
        expected_size=len(xml),
    )


def test_a_readable_parameter_becomes_an_entry_with_an_exact_pair() -> None:
    catalog = _build(
        _document(_parameter("P8", conversions='<conversion units="rpm" expr="x/4"/>'))
    )
    assert len(catalog.parameters) == 1
    entry = catalog.parameters[0]
    assert (entry.id, entry.source_id) == ("p8", "P8")
    assert (entry.address, entry.byte_length) == (0x00000E, 1)
    assert (entry.capability.byte_index, entry.capability.bit) == (8, 0)
    assert str(entry.conversion.affine.slope) == "1/4"
    assert entry.conversion.units == "rpm"


def test_the_alternate_units_are_kept_next_to_the_first_one() -> None:
    conversions = (
        '<conversion units="C" expr="x-40"/>'
        '<conversion units="F" expr="32+9*(x-40)/5"/>'
    )
    catalog = _build(_document(_parameter("P2", conversions=conversions)))
    entry = catalog.parameters[0]
    assert entry.conversion.units == "C"
    assert [item.units for item in entry.alternates] == ["F"]


@pytest.mark.parametrize(
    ("target", "reason"),
    [
        ("2", ExclusionReason.TCU_MODULE),
        ("7", ExclusionReason.UNKNOWN_TARGET),
        (None, None),
    ],
)
def test_the_module_decides_whether_a_parameter_is_readable(
    target: str | None, reason: ExclusionReason | None
) -> None:
    catalog = _build(_document(_parameter("P1", target=target)))
    if reason is None:
        assert len(catalog.parameters) == 1
        assert catalog.parameters[0].target in ENGINE_TARGETS
    else:
        assert not catalog.parameters
        assert catalog.excluded[0].reason is reason


def test_a_value_from_two_places_is_refused_with_both_addresses() -> None:
    addresses = "<address>0x00008D</address><address>0x00015A</address>"
    catalog = _build(_document(_parameter("P148", addresses=addresses)))
    entry = catalog.excluded[0]
    assert entry.reason is ExclusionReason.NON_ADJACENT_ADDRESSES
    assert "0x00008D" in entry.detail and "0x00015A" in entry.detail


@pytest.mark.parametrize(
    ("addresses", "conversions", "reason"),
    [
        (
            '<address length="3">0x000010</address>',
            "",
            ExclusionReason.UNSUPPORTED_WIDTH,
        ),
        ('<address bit="3">0x00000E</address>', "", ExclusionReason.BIT_IN_ADDRESS),
        (
            "",
            '<conversion units="deg" expr="x" storagetype="int8"/>',
            ExclusionReason.SIGNED_STORAGE,
        ),
        (
            "",
            '<conversion units="deg" expr="x" endian="little"/>',
            ExclusionReason.UNSUPPORTED_ENDIAN,
        ),
        (
            "",
            (
                '<conversion units="%" expr="x"><replacements>'
                '<replacement attribute="x">1</replacement></replacements>'
                "</conversion>"
            ),
            ExclusionReason.REPLACEMENTS,
        ),
        (
            "",
            '<conversion units="%" expr="x*x"/>',
            ExclusionReason.NON_AFFINE_EXPRESSION,
        ),
    ],
)
def test_an_entry_the_generator_cannot_read_is_named_not_dropped(
    addresses: str, conversions: str, reason: ExclusionReason
) -> None:
    parameter = _parameter(
        "P1",
        addresses=addresses or "<address>0x00000E</address>",
        conversions=conversions or '<conversion units="rpm" expr="x/4"/>',
    )
    catalog = _build(_document(parameter))
    assert not catalog.parameters
    assert catalog.excluded[0].reason is reason


def test_two_names_for_one_identifier_are_refused_rather_than_merged() -> None:
    parameters = _parameter("P1") + _parameter("p1", name="Other")
    catalog = _build(_document(parameters))
    assert len(catalog.parameters) == 1
    assert catalog.excluded[0].reason is ExclusionReason.DUPLICATE_IDENTIFIER
    assert catalog.excluded[0].detail == "p1"


def test_a_computed_parameter_is_shown_as_unsupported() -> None:
    parameters = _parameter("P8") + _parameter("P12")
    computed = _computed("P200", "P8,P12")
    catalog = _build(_document(parameters, computed=computed))
    entry = catalog.excluded[0]
    assert entry.source_id == "P200"
    assert entry.reason is ExclusionReason.COMPUTED
    assert "2 dependencies" in entry.detail


def test_a_switch_of_the_other_module_is_not_carried_into_the_catalogue() -> None:
    switches = (
        '<switch id="S1" name="Engine" desc="" byte="0x000061" bit="6"'
        ' ecubyteindex="19" target="1"/>'
        '<switch id="S2" name="Gearbox" desc="" byte="0x000062" bit="6"'
        ' ecubyteindex="19" target="2"/>'
    )
    catalog = _build(_document(switches=switches))
    assert [item.id for item in catalog.switches] == ["s1"]
    assert catalog.excluded[0].reason is ExclusionReason.TCU_MODULE
    assert "switch" in catalog.excluded[0].detail


def test_extended_parameters_are_counted_and_not_generated() -> None:
    catalog = _build(_document(_parameter("P1")))
    assert catalog.ecuparam_count == 1
    assert "E1" not in {item.source_id for item in catalog.parameters}


def test_the_definition_file_itself_is_not_tracked_by_git() -> None:
    """A local copy under `references/` is fine; a committed one is not.

    `references/` is ignored on purpose - that is where the source lives when
    somebody regenerates the catalogue - so the check is about Git, not about
    the disk.
    """
    git = shutil.which("git")
    if git is None:
        pytest.skip("git is not available")
    listed = subprocess.run(
        [git, "ls-files", "-z"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    tracked = [name for name in listed.split("\0") if name.endswith(".xml.gz")]
    assert not tracked


def test_a_different_file_is_refused() -> None:
    xml = _document(_parameter("P1"))
    with pytest.raises(CatalogSourceError):
        build_catalog(xml)
    with pytest.raises(CatalogSourceError):
        build_catalog(xml, expected_sha256="0" * 64, expected_size=len(xml))


def test_the_generator_does_not_parse_xml_or_evaluate_expressions() -> None:
    source = (ROOT / "src/subaru_mcp/catalog/generator.py").read_text(encoding="utf-8")
    for forbidden in ("eval(", "exec(", "xml.etree", "xml.parsers", "import ast"):
        assert forbidden not in source, forbidden


def test_the_generated_module_holds_data_and_no_evaluation() -> None:
    source = (ROOT / GENERATED_MODULE).read_text(encoding="utf-8")
    for forbidden in ("eval(", "exec(", "import ast"):
        assert forbidden not in source, forbidden
    assert PINNED_SHA256 in source


@needs_source
def test_the_pinned_file_yields_the_committed_module() -> None:
    assert PINNED is not None
    xml = PINNED.read_bytes()
    if PINNED.suffix == ".gz":
        import gzip

        xml = gzip.decompress(xml)
    catalog = build_catalog(xml, source_file=PINNED.name)
    assert render_module(catalog) == (ROOT / GENERATED_MODULE).read_text(
        encoding="utf-8"
    )


@needs_source
def test_the_pinned_file_yields_a_stable_catalogue() -> None:
    assert PINNED is not None
    xml = PINNED.read_bytes()
    if PINNED.suffix == ".gz":
        import gzip

        xml = gzip.decompress(xml)
    catalog = build_catalog(xml, source_file=PINNED.name)
    assert len(catalog.parameters) == 183
    assert len(catalog.switches) == 104
    assert catalog.ecuparam_count == 204
    assert {item.target for item in catalog.parameters} <= ENGINE_TARGETS
    assert catalog.reason_counts() == {
        "computed": 10,
        "non_adjacent_addresses": 1,
        "tcu_module": 119,
    }
    p148 = next(item for item in catalog.excluded if item.source_id == "P148")
    assert p148.reason is ExclusionReason.NON_ADJACENT_ADDRESSES
    assert [item.source_id for item in catalog.parameters] == sorted(
        item.source_id for item in catalog.parameters
    )
    assert catalog == generated.CATALOG


@needs_source
def test_the_tool_regenerates_the_committed_module() -> None:
    assert PINNED is not None
    result = subprocess.run(
        [sys.executable, "tools/build_catalog.py", "--source", str(PINNED), "--check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
