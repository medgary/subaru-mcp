"""Regression cases for independent review of the submitted catalog."""

from dataclasses import replace

import pytest

from subaru_mcp.catalog import reference
from subaru_mcp.catalog.directory import Directory
from subaru_mcp.catalog.model import Catalog, demo
from subaru_mcp.catalog.policy import Session, decode, evaluate
from subaru_mcp.registry.model import Capability
from subaru_mcp.registry.romraider import (
    RomRaiderAddress,
    RomRaiderConversion,
    RomRaiderParameter,
)

C = demo()


@pytest.mark.parametrize(
    "bad_field",
    [
        "units",
        "label",
        "side",
        "endian",
        "storage",
        "replacement",
        "duplicate",
        "width",
        "bit",
        "target",
        "expression",
    ],
)
def test_candidate_crosscheck(bad_field):
    name = "Intake VVT Advance Angle Right"
    conv = RomRaiderConversion("degrees", "x-50", None, None, False)
    d = RomRaiderParameter(
        "P48",
        name,
        "synthetic",
        (RomRaiderAddress(1000, 1, None),),
        Capability(14, 7),
        (conv,),
        "1",
        "fixture",
        "fixture",
    )
    row = {
        "n": name,
        "ru": "Угол справа",
        "t": 1,
        "a": [1000, 1, -1],
        "dep": [],
        "b": 14,
        "cb": 7,
    }
    assert reference._parameter(d, row).formula == "candidate"
    if bad_field == "label":
        row["n"] = "Private"
    elif bad_field == "side":
        d = replace(d, name=name.replace("Right", "Left"))
    elif bad_field == "duplicate":
        d = replace(d, conversions=(conv, conv))
    elif bad_field == "width":
        row["a"] = [1000, 2, -1]
    elif bad_field == "bit":
        row["cb"] = 6
    elif bad_field == "target":
        row["t"] = 3
    else:
        changes = {
            "units": {"units": "%"},
            "endian": {"endian": "little"},
            "storage": {"storage_type": "int8"},
            "replacement": {"has_replacements": True},
            "expression": {"expression": "x+50"},
        }
        d = replace(d, conversions=(replace(conv, **changes[bad_field]),))
    with pytest.raises(ValueError):
        reference._parameter(d, row)


S = Session(
    "sample",
    C.version,
    "ssm",
    frozenset(["avcs", "fuel"]),
    True,
    True,
    b"\xff" * 96,
    conditional=frozenset(["p48", "p49", "p50", "p51"]),
    operation_allowed=True,
)


@pytest.mark.parametrize(
    "change",
    [
        {"address": 42},
        {"capability": Capability(8, 3)},
        {"ru": "PRIVATE_MARKER"},
        {"en": "x*32"},
        {"en": "/home/private/secret"},
        {"revision": "9738a14223fda375d87e5d587899b09cc4d94808"},
        {"source_id": "P49"},
        {"source_hash": "changed"},
    ],
)
def test_altered_candidate_cannot_be_published(change):
    with pytest.raises(ValueError, match="invalid_argument"):
        Catalog((replace(C.get("p48"), **change),))


@pytest.mark.parametrize("key", ["p52", "p53", "p48", "p1", "demo1"])
def test_direct_policy_does_not_promote_untrusted_records(key):
    catalog = demo(b'{"schema":"subaru-catalog/1","extra":[1]}')
    altered = replace(
        catalog.get(key),
        formula="verified",
        unit="%",
        conversion="identity",
        group="fuel",
    )
    try:
        assert (
            evaluate(altered, replace(S, version=catalog.version), catalog.version)[1]
            == "blocked"
        )
    except ValueError as exc:
        assert str(exc) == "invalid_argument"
    with pytest.raises(ValueError, match="invalid_argument"):
        decode(altered, b"\x80")


def test_single_snapshot_of_input():
    class Changing(list):
        def __iter__(self):
            if getattr(self, "seen", False):
                return iter([replace(C.get("p48"), address=99)])
            self.seen = True
            return super().__iter__()

    source = Changing([C.get("p1")])
    result = Catalog(source)
    assert result.entries == (C.get("p1"),)


def test_cursor_scope_filter_and_session():
    d = Directory(C)
    old = d.search({"session_id": "sample", "limit": 1}, S)["next_cursor"]
    with pytest.raises(ValueError):
        d.search(
            {"session_id": "other", "limit": 1, "cursor": old},
            replace(S, session_id="other"),
        )


def test_same_address_is_ambiguous():
    entries = [
        replace(
            C.get("p1"),
            key=f"p{n}",
            source_id=f"P{n}",
            formula="unsupported",
            conversion="unavailable",
            group="engine",
            unit=None,
            aliases=("motor", "двигатель"),
            target=t,
        )
        for n, t in ((901, 1), (902, 1), (903, 3))
    ]
    assert [e.ambiguous for e in reference._resolve_overlaps(entries)] == [
        True,
        True,
        False,
    ]


def test_overlapping_byte_ranges():
    first = replace(C.get("p1"), width=2)
    second = replace(C.get("p2"), address=first.address + 1)
    assert all(
        e.ambiguous and e.unit is None
        for e in reference._resolve_overlaps([first, second])
    )


@pytest.mark.parametrize(
    "key,expected",
    [
        ("DEMO-A", True),
        ("DEMO-AA", False),
        ("demo-a", False),
        ("", False),
        (None, False),
    ],
)
def test_rom_match_is_exact_and_is_not_permission(key, expected):
    item = C.get("e1")
    assert item.matches_rom(key) is expected
    assert (
        evaluate(item, replace(S, groups=frozenset(["extended"])), C.version)[1]
        == "blocked"
    )
    with pytest.raises(ValueError):
        decode(item, b"x")


def test_origin_is_internal():
    item = C.get("rpm")
    assert item.origin.path.endswith("obd/pids.py")
    assert item.origin.selector and item.origin.reason
    assert len(item.source_hash) == 64
    assert item.origin.path not in str(Directory(C).info({"parameter_id": "rpm"}))


def test_same_id_with_mismatched_definition_is_not_a_valid_profile():
    with pytest.raises(ValueError):
        Catalog((replace(C.get("rpm"), address=float(C.get("rpm").address)),))


def test_wrong_membership():
    subset = Catalog((C.get("p1"),))
    with pytest.raises(ValueError):
        evaluate(C.get("p48"), replace(S, version=subset.version), subset.version)


@pytest.mark.parametrize(
    "key,expected",
    [
        ("load", 100),
        ("coolant", 215),
        ("stft", 99.21875),
        ("ltft", 99.21875),
        ("map", 255),
        ("rpm", 16383.75),
        ("speed", 255),
        ("timing", 63.5),
        ("iat", 215),
        ("maf", 655.35),
        ("throttle", 100),
        ("baro", 255),
    ],
)
def test_obd_contract(key, expected):
    item = C.get(key)
    assert decode(item, b"\xff" * item.width) == pytest.approx(expected)
    with pytest.raises(ValueError):
        decode(item, b"\xff" * (item.width + 1))


def test_no_io_or_workers(monkeypatch):
    import asyncio
    import builtins
    import io
    import socket
    import threading

    def deny(*args, **kwargs):
        pytest.fail("unexpected side effect")

    with monkeypatch.context() as m:
        for module, attr in [
            (io, "open"),
            (builtins, "open"),
            (threading.Thread, "start"),
            (asyncio, "create_task"),
            (socket, "socket"),
        ]:
            m.setattr(module, attr, deny)
        view = Directory(demo())
        assert view.search({"query": "VVT"})["items"]
        with pytest.raises(ValueError):
            view.info({"parameter_id": "missing"})
        with pytest.raises(ValueError):
            view.search({"limit": False})
        with pytest.raises(ValueError):
            demo(b'{"schema":"bad"}')


def test_legacy_and_avcs_origin():
    item = C.get("p48")
    assert item.origin.path == "synthetic"
    assert (
        reference.XML_DIGEST
        == "e5fa42e381eae904437f87319bd891cc497340d1c4758dde6f652f8eeeccc68f"
    )
