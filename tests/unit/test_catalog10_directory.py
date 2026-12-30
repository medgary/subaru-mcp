import json
from dataclasses import replace

import pytest

from subaru_mcp.catalog.directory import Directory
from subaru_mcp.catalog.model import demo
from subaru_mcp.catalog.policy import Session

C = demo()
S = Session(
    "sample",
    C.version,
    "ssm",
    frozenset(["avcs"]),
    True,
    True,
    bytes(6) + b"\xfe",
    conditional=frozenset(["p48"]),
    operation_allowed=True,
)


@pytest.fixture
def directory():
    return Directory(C)


@pytest.mark.parametrize(
    "query,key",
    [
        ("распредвал", "p48"),
        ("ФАЗЫ газораспределения", "p49"),
        ("avcs", "p50"),
        ("vvt", "p49"),
        ("OCV", "p51"),
        ("неровность", "p70"),
        ("Roughness", "p63"),
        ("топливные коррекции", "p3"),
        ("обороты", "rpm"),
        ("нагрузка", "load"),
        ("температура ОЖ", "coolant"),
        ("p52", "p52"),
    ],
)
def test_search(directory, query, key):
    assert key in {
        x["parameter_id"] for x in directory.search({"query": query})["items"]
    }


@pytest.mark.parametrize(
    "request_data",
    [
        {"query": ""},
        {"query": None},
        {"query": "a" * 81},
        {"limit": False},
        {"limit": 0},
        {"limit": 51},
        {"cursor": "madeup"},
        {"protocol": "fake"},
        {"group": "x-"},
        {"session_id": "x"},
        {"unknown": 1},
        {"query": 1},
    ],
)
def test_invalid(directory, request_data):
    with pytest.raises(ValueError):
        directory.search(request_data)


def test_pages(directory):
    req = {"limit": 4}
    keys = []
    while True:
        page = directory.search(req)
        keys.extend(x["parameter_id"] for x in page["items"])
        if not page["next_cursor"]:
            break
        req["cursor"] = page["next_cursor"]
    assert keys == [x.key for x in C.entries]


@pytest.mark.parametrize(
    "patch",
    [
        {"query": "xx"},
        {"limit": 1},
        {"group": "avcs"},
        {"protocol": "obd"},
        {"session_id": "sample"},
    ],
)
def test_scope(directory, patch):
    cursor = directory.search({})["next_cursor"]
    with pytest.raises(ValueError):
        directory.search(
            {"cursor": cursor, **patch}, S if "session_id" in patch else None
        )


def test_expired():
    clock = [0]
    directory = Directory(C, lambda: clock[0])
    cursor = directory.search({})["next_cursor"]
    clock[0] = 1000
    with pytest.raises(ValueError):
        directory.search({"cursor": cursor})


def test_ambiguous(directory):
    for key, error in [
        ("e1", "parameter_ambiguous"),
        ("nonsense", "parameter_unknown"),
    ]:
        with pytest.raises(ValueError, match=error):
            directory.info({"parameter_id": key})


def test_policy(directory):
    req = {"parameter_id": "p48", "session_id": "sample"}
    assert directory.info(req, S)["admission_status"] == "conditional"
    assert (
        directory.info(req, replace(S, revoked=True))["admission_status"]
        == "not_admitted"
    )
    assert (
        directory.info({"parameter_id": "p52", "session_id": "sample"}, S)["unit"]
        is None
    )


def test_flow(directory, monkeypatch):
    import builtins
    import socket

    def fail(*args, **kwargs):
        raise AssertionError

    with monkeypatch.context() as m:
        m.setattr(socket, "socket", fail)
        m.setattr(builtins, "open", fail)
        for key in ["p48", "p70", "p3", "rpm"]:
            item = directory.info({"parameter_id": key})
            assert item["admission_status"] == "not_evaluated"
            assert "value" not in item
            assert directory.search({"query": key})["items"]
        assert (
            directory.info({"parameter_id": "rpm", "session_id": "sample"}, S)[
                "admission_status"
            ]
            == "not_admitted"
        )


def test_safe(directory):
    payload = json.dumps(directory.search({"limit": 50, "session_id": "sample"}, S))
    for marker in [
        "sample",
        "address",
        "capabilities",
        "source_hash",
        "source_id",
        "byte_index",
        "x*100",
        "0x",
        "raw_data",
    ]:
        assert marker not in payload
    assert "definition_digest" in payload
