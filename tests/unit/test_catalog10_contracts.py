"""Cross-check catalog boundaries independently of local references."""

import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from subaru_mcp.catalog.directory import Directory
from subaru_mcp.catalog.model import Catalog, Entry, _publish, demo
from subaru_mcp.catalog.policy import Session, evaluate
from subaru_mcp.registry.model import Capability

C = demo()
S = Session(
    "sample",
    C.version,
    "ssm",
    frozenset(["avcs", "fuel"]),
    True,
    True,
    b"\xff" * 96,
    operation_allowed=True,
)


@pytest.mark.parametrize(
    "change",
    [
        {"key": "P1"},
        {"key": "p1/../secret"},
        {"capability": Capability(7, 7)},
        {"capability": Capability(8, 8)},
        {"width": True},
        {"target": True},
        {"target": 0},
        {"target": 2},
        {"address": -1},
        {"address": True},
        {"formula": "MARKER"},
        {"revision": "PRIVATE_MARKER"},
        {"group": "a/secret"},
        {"aliases": ["MARKER"]},
        {"aliases": ("C:/PRIVATE_MARKER",)},
        {"unit": "PRIVATE_MARKER"},
        {"conversion": "x*MARKER"},
        {"ru": "C:/PRIVATE_MARKER"},
        {"en": "0xDEADBEEF"},
        {"conversion_version": "PRIVATE_MARKER"},
    ],
)
def test_fail_closed_definition(change):
    with pytest.raises(ValueError, match="^invalid_argument$"):
        Directory(Catalog((replace(C.get("p1"), **change),))).search({})


def test_a_transmission_parameter_cannot_enter_the_catalog():
    """The catalogue is engine-only; `target="2"` is refused before any request exists."""
    with pytest.raises(ValueError, match="^invalid_argument$"):
        Catalog((replace(C.get("p1"), target=2),))


def test_a_shared_module_parameter_stays_publishable():
    """`target=3` (engine and transmission both) is not a reason to drop a parameter."""
    entry = _publish(
        [
            Entry(
                "demo_module",
                "Shared gauge",
                "Общий канал",
                "engine",
                ("канал", "gauge"),
                "parameter",
                "P8",
                "fixture-1",
                "fixture",
                Capability(20, 1),
                0x1000,
                1,
                3,
                "identity",
                "count",
                "candidate",
            )
        ]
    ).get("demo_module")
    assert entry.target == 3


@pytest.mark.parametrize("key", ["p52", "p53"])
def test_conflict_cannot_be_promoted(key):
    with pytest.raises(ValueError):
        Catalog(
            (replace(C.get(key), formula="verified", unit="%", conversion="identity"),)
        )


def test_order_and_case():
    assert Catalog(tuple(reversed(C.entries))).version == C.version
    with pytest.raises(ValueError):
        Catalog((*C.entries, C.get("p1")))


def test_unknown_after_bit():
    e = replace(
        C.get("p48"),
        key="p900",
        source_id="P900",
        group="engine",
        aliases=("motor", "двигатель"),
        formula="unsupported",
        unit=None,
        conversion="unavailable",
    )
    with pytest.raises(ValueError, match="invalid_argument"):
        evaluate(e, S, C.version)
    fixture = _publish([e])
    assert evaluate(
        fixture.get("p900"),
        replace(S, version=fixture.version, groups=frozenset(["engine"])),
        fixture.version,
    ) == (
        "supported",
        "blocked",
        ["formula_unsupported"],
    )


@pytest.mark.parametrize(
    "field",
    [
        "host",
        "port",
        "formula",
        "address",
        "path",
        "raw",
        "sql",
        "permissions",
        "description_ru",
        "provenance",
    ],
)
def test_untrusted_fields(field):
    for call in [Directory(C).search, Directory(C).info]:
        with pytest.raises(ValueError, match="^invalid_argument$"):
            call({field: "PRIVATE_MARKER"})


def test_import_and_queries_do_not_connect():
    script = """
import sys
sys.path.insert(0,"src")
def hook(event,args):
    if event.startswith("socket."):
        raise AssertionError(event)
sys.addaudithook(hook)
from subaru_mcp.catalog.model import demo
from subaru_mcp.catalog.directory import Directory
from subaru_mcp.catalog.reference import build_reference
d=Directory(demo())
assert d.search({"query":"AVCS"})["items"]
assert d.info({"parameter_id":"rpm"})["protocol"]=="obd"
"""
    subprocess.run(
        [sys.executable, "-B", "-c", script],
        cwd=Path(__file__).resolve().parents[2],
        check=True,
        timeout=30,
    )


def test_public_projection():
    d = Directory(C)
    results = d.search({"session_id": "sample", "limit": 50}, S)
    assert len(results["items"]) == 27
    assert len(d.search({})["items"]) == 20
    assert json.loads(json.dumps(results)) == results
    assert all(
        len(set(row["reasons"])) == len(row["reasons"]) for row in results["items"]
    )
