import json
from dataclasses import replace

import pytest

from subaru_mcp.catalog.directory import Directory
from subaru_mcp.catalog.model import Catalog, demo, strict
from subaru_mcp.catalog.policy import Session, decode, evaluate, support
from subaru_mcp.catalog.reference import INDEX, _selected, build_reference
from subaru_mcp.obd.evidence import ObdCapabilityEvidence
from subaru_mcp.registry.model import Capability

C = demo()
S = Session(
    "abc",
    C.version,
    "ssm",
    frozenset(["engine", "fuel", "avcs"]),
    True,
    True,
    bytes([255]) * 96,
    operation_allowed=True,
)


def test_aliases():
    for item in C.entries:
        assert item.aliases
        assert item.en and item.ru


@pytest.mark.parametrize(
    "value",
    [
        b'{"limit":1,"limit":2}',
        b'{"limit":NaN}',
        b'{"limit":1.0}',
        b'{"query":null}',
        b'{"query":"a","alias":"private"}',
        b'{"query":"\\ud800"}',
        b" " * 65537,
        b"\xff",
    ],
)
def test_untrusted(value):
    with pytest.raises(ValueError, match="^invalid_argument$"):
        Directory(C).search(value)


def test_catalog_extension():
    data = {
        "schema": "subaru-catalog/1",
        "extra": [{"channel": 17, "conversion": "percent_u8", "byte": 43, "bit": 0}],
    }
    c = demo(json.dumps(data).encode())
    item = c.get("demo17")
    assert item.capability == Capability(43, 0)
    assert decode(item, b"\xff") == 100
    assert (
        evaluate(
            item,
            replace(S, version=c.version, conditional=frozenset(["demo17"])),
            c.version,
        )[1]
        == "not_admitted"
    )
    data["extra"][0]["conversion"] = "identity"
    c2 = demo(json.dumps(data).encode())
    assert c2.version != c.version and decode(item, b"\xff") == 100


@pytest.mark.parametrize(
    "change",
    [
        {"channel": True},
        {"byte": 7},
        {"bit": 8},
        {"bit": False},
        {"conversion": "eval(1)"},
        {"aliases": ["private"]},
        {"address": 123},
        {"name_ru": "private"},
        {"source_revision": "private"},
    ],
)
def test_bad_definition(change):
    row = {"channel": 2, "conversion": "identity", "byte": 8, "bit": 1, **change}
    with pytest.raises(ValueError, match="^invalid_argument$"):
        demo(json.dumps({"schema": "subaru-catalog/1", "extra": [row]}).encode())


def test_mask():
    cap = bytes(6) + b"\xfe" + bytes(29)
    for index, bit, expected in [
        (14, 0, "unsupported"),
        (14, 7, "supported"),
        (43, 0, "unsupported"),
        (44, 0, "unknown"),
    ]:
        payload = {
            "schema": "subaru-catalog/1",
            "extra": [
                {"channel": 1, "byte": index, "bit": bit, "conversion": "identity"}
            ],
        }
        e = demo(json.dumps(payload).encode()).get("demo1")
        assert e.capability == Capability(index, bit)
        assert support(e, replace(S, capabilities=cap)) == expected


def test_obd_context():
    masks = ObdCapabilityEvidence(bytes.fromhex("00100000"))
    s = replace(S, protocol="obd", masks=masks)
    assert evaluate(C.get("rpm"), s, C.version)[:2] == ("supported", "admitted")
    assert evaluate(C.get("rpm"), replace(s, fresh=False), C.version)[0] == "unknown"
    assert evaluate(C.get("load"), s, C.version)[0] == "unsupported"
    assert decode(C.get("rpm"), bytes(2)) == 0


@pytest.mark.parametrize("key", ["p48", "p49", "p50", "p51"])
def test_conditional_zero(key):
    item = C.get(key)
    assert decode(item, b"\x00") == (-50 if key in ("p48", "p49") else 0)
    assert decode(item, b"\x80") == pytest.approx(
        78 if key in ("p48", "p49") else 12800 / 255
    )


@pytest.mark.parametrize("matched,fresh", [(True, True), (False, True), (False, False)])
def test_extended(matched, fresh):
    state = evaluate(
        C.get("e1"),
        replace(
            S, groups=frozenset(["extended"]), identity_matches=matched, fresh=fresh
        ),
        C.version,
    )
    assert state[1] == "blocked" and "definition_ambiguous" in state[2]


def test_search_matches_card():
    d = Directory(C)
    rows = d.search(
        {"query": "OCV", "group": "avcs", "protocol": "ssm", "session_id": "abc"}, S
    )["items"]
    assert {x["parameter_id"] for x in rows} == {"p50", "p51", "p52", "p53"}
    for row in rows:
        info = d.info({"parameter_id": row["parameter_id"], "session_id": "abc"}, S)
        assert all(info[k] == v for k, v in row.items())
    assert d.search({"query": "x" * 80, "limit": 50})["items"] == []
    with pytest.raises(ValueError):
        d.info({"parameter_id": "p48", "session_id": "xyz"}, S)


def test_scope_and_fingerprint():
    entry = C.get("p1")
    changed = replace(entry, source_hash="private", source_id="private")
    assert entry.fingerprint != changed.fingerprint
    with pytest.raises(ValueError, match="invalid_argument"):
        Catalog((changed,))
    view = Directory(Catalog((entry,)))
    assert "private" not in json.dumps(view.info({"parameter_id": "p1"}))
    assert "private" not in json.dumps(view.search({}))
    cursor = Directory(C).search({})["next_cursor"]
    with pytest.raises(ValueError):
        view.search({"cursor": cursor})


def test_bad_sources(tmp_path):
    p = tmp_path / "private"
    p.write_bytes(b"{}")
    with pytest.raises(ValueError, match="^invalid_reference$"):
        build_reference(tmp_path, p)
    assert p.read_bytes() == b"{}"


def test_selection():
    sel = {"schema": "subaru-selection/1", "source_sha256": INDEX.upper()}
    idx = {}
    for section, name, n in (
        ("params", "parameters", 58),
        ("switches", "switches", 40),
        ("ecuparams", "extended", 55),
    ):
        ids = [f"{name.upper()}{i}" for i in range(n)]
        sel[name] = ids
        idx[section] = [{"id": i} for i in reversed(ids)]
    assert len(_selected(sel, idx)) == 153
    idx["params"][0] = idx["params"][1]
    with pytest.raises(ValueError):
        _selected(sel, idx)
    with pytest.raises(ValueError):
        strict(b'{"x":{"v":1,"v":2}}')
