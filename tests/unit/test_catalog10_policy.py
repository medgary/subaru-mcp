from dataclasses import replace

import pytest

from subaru_mcp.catalog.model import demo
from subaru_mcp.catalog.policy import Session, decode, evaluate, support
from subaru_mcp.hardware_qa02.catalog import TRUSTED_BY_ID, convert_value
from subaru_mcp.obd.evidence import ObdCapabilityEvidence

C = demo()
S = Session(
    "sample",
    C.version,
    "ssm",
    frozenset(["engine", "avcs", "roughness", "fuel", "extended"]),
    True,
    True,
    b"\xff" * 96,
    operation_allowed=True,
)


@pytest.mark.parametrize("key", list(TRUSTED_BY_ID))
@pytest.mark.parametrize("n", [0, 1, 128, 255])
def test_legacy(key, n):
    assert decode(C.get(key), bytes([n])) == convert_value(TRUSTED_BY_ID[key], n)


@pytest.mark.parametrize(
    "key,expected",
    [("p48", 205), ("p49", 205), ("p50", 100), ("p51", 100), ("rpm", 16383.75)],
)
def test_candidates(key, expected):
    e = C.get(key)
    assert decode(e, bytes([255]) * e.width) == expected
    with pytest.raises(ValueError):
        decode(e, b"")


@pytest.mark.parametrize("key", ["p52", "p53", "e1"])
def test_block(key):
    e = C.get(key)
    with pytest.raises(ValueError):
        decode(e, b"\x00")
    assert (
        evaluate(e, replace(S, conditional=frozenset([key])), C.version)[1] == "blocked"
    )


def test_capability():
    e = C.get("p48")
    assert support(e, replace(S, capabilities=bytes(6))) == "unknown"
    assert support(e, replace(S, capabilities=bytes(6) + b"\xfe")) == "supported"
    assert support(e, replace(S, capabilities=bytes(7))) == "unsupported"


@pytest.mark.parametrize(
    "first,second,expected",
    [
        (None, None, "unknown"),
        (bytes(4), None, "unsupported"),
        (bytes.fromhex("00000001"), None, "unknown"),
        (bytes.fromhex("00000001"), bytes.fromhex("00002000"), "supported"),
    ],
)
def test_obd(first, second, expected):
    assert (
        support(
            C.get("baro"),
            replace(S, protocol="obd", masks=ObdCapabilityEvidence(first, second)),
        )
        == expected
    )


def test_conditional():
    s = replace(S, conditional=frozenset(["p48"]))
    assert evaluate(C.get("p48"), s, C.version)[1] == "conditional"
    assert evaluate(C.get("p49"), s, C.version)[1] == "not_admitted"
    assert evaluate(C.get("p1"), s, C.version)[1] == "admitted"


@pytest.mark.parametrize(
    "changes",
    [
        {"revoked": True},
        {"expired": True},
        {"groups": frozenset()},
        {"identity_matches": False},
        {"fresh": False},
        {"version": "other"},
        {"protocol": "obd"},
        {"operation_allowed": False},
        {"capabilities": b""},
    ],
)
def test_denial(changes):
    assert evaluate(C.get("p1"), replace(S, **changes), C.version)[1] in (
        "not_admitted",
        "blocked",
    )
