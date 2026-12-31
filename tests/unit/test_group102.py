"""Sprint 10.2. T-GR numbers refer to the accepted validation matrix."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

from subaru_mcp.simulator.ecu import VirtualEcu
from subaru_mcp.simulator.group import Denied, Grant, GroupCapability, GroupSimulator
from subaru_mcp.ssm.codec import SsmCodecError, encode_read


@pytest.mark.parametrize("operation", ["fail", "finish"])
def test_writer_changed_between_gates(operation):
    sim = GroupSimulator()
    plan = sim.prepare(("C", "D"))
    getattr(sim.archive, operation)()
    with pytest.raises(Denied):
        sim.send(plan)
    assert sim.counters == (0, 0, 0, 0)


def test_foreign_plan():
    a, b = GroupSimulator(), GroupSimulator()
    foreign = a.prepare(("A", "Z"))
    assert b.prepare(("A", "Z")) == foreign
    with pytest.raises(Denied):
        b.send(foreign)
    assert b.counters[0] == 0


def test_cannot_join_different_operations():
    a, b = GroupSimulator(), GroupSimulator(Grant(session="other"))
    a.send(a.prepare(("C", "D")))
    with pytest.raises(Denied):
        a.archive.append(b.send(b.prepare(("C", "D"))))


def test_group_of_eleven_addresses():
    sim = GroupSimulator()
    with pytest.raises(Denied, match="size"):
        sim.prepare(tuple("ABCDEFGK"))
    assert sim.counters[0] == 0


def test_invalid_capability_flags():
    sim = GroupSimulator(Grant(capability=GroupCapability(multi_rx=1)))
    with pytest.raises(Denied):
        sim.prepare(("C", "D"))


@pytest.mark.parametrize(
    "names,k",
    [
        ("CD", 2),
        ("CDEF", 4),
        ("CDEFGHI", 7),
        ("A", 2),
        ("AB", 4),
        ("ABCDEFGH", 10),
        ("CDEFGH", 6),
        ("ZA", 3),
    ],
)
def test_one_exact_exchange(monkeypatch, names, k):
    # 02–04,06–08,42,49
    calls = []
    original = VirtualEcu.handle_request

    def spy(self, body, *, is_can):
        calls.append((body, is_can))
        return original(self, body, is_can=is_can)

    monkeypatch.setattr(VirtualEcu, "handle_request", spy)
    sim = GroupSimulator()
    plan = sim.prepare(tuple(names))
    result = sim.send(plan)
    assert len(calls) == 1 and calls[0][1] is True
    assert len(calls[0][0]) == 2 + 3 * k
    assert len(plan.digest) == 64
    assert result.error is None
    assert tuple(v.key for v in result.values) == tuple(names)
    assert all(v.quality == "good" for v in result.values)
    assert sim.counters == (1, k, len(names), len(names))
    if names == "ZA":
        assert tuple(v.value for v in result.values) == (3, 258)
    assert sim.archive.records == (result,)


def test_codec_only_05():
    assert len(encode_read(tuple(range(84)))) == 254
    with pytest.raises(SsmCodecError):
        encode_read(tuple(range(85)))


@pytest.mark.parametrize(
    "names",
    [
        (),
        ("C",),
        ("A", "A"),
        ("C", "alias"),
        ("A", "unknown"),
        ("A", "ambiguous"),
        ("P52", "P53"),
        ("P48", "P49"),
        ("A", "rom"),
        ("A", "obd"),
        tuple("ABCDEFGHI"),
        tuple("ABCDEFGH" + "I"),
        "AB",
        ("C", True),
    ],
)
def test_denied_09_to_15_24_40(names):
    sim = GroupSimulator()
    with pytest.raises(Denied):
        sim.prepare(names)
    assert sim.counters == (0, 0, 0, 0) and not sim.archive.records


@pytest.mark.parametrize(
    "cap,names",
    [
        (GroupCapability(max_read_addresses=1), "CD"),
        (GroupCapability(max_read_addresses=2), "CDEF"),
        (GroupCapability(multi_rx=False), "CDEFGHI"),
        (GroupCapability(multi_tx=False), "CD"),
        (GroupCapability(single_shot=False), "CD"),
    ],
)
def test_transport_33_45_46(cap, names):
    sim = GroupSimulator(Grant(capability=cap))
    with pytest.raises(Denied):
        sim.prepare(tuple(names))
    assert sim.counters[0] == 0


@pytest.mark.parametrize(
    "change",
    [
        {"revoked": True},
        {"owner": "other"},
        {"identity": "other"},
        {"catalog_version": "v2"},
        {"generation": 2},
        {"profile_revision": 2},
        {"grant_revision": 2},
        {"allowed": ("C",)},
        {"stopped": True},
        {"session": "changed"},
        {"queue_free": False},
    ],
)
def test_second_gate_16_to_18_36(change):
    sim = GroupSimulator()
    plan = sim.prepare(("C", "D"))
    sim.update(replace(sim.grant, **change))
    with pytest.raises(Denied):
        sim.send(plan)
    assert sim.counters == (0, 0, 0, 0)


def test_plan_substitution_37():
    sim = GroupSimulator()
    plan = sim.prepare(("A", "Z"))
    with pytest.raises(Denied):
        sim.send(replace(plan, ids=("C", "D")))
    assert sim.counters[0] == 0


def test_replay_and_race_19():
    sim = GroupSimulator()
    plan = sim.prepare(("C", "D"))

    def call(_):
        try:
            return sim.send(plan)
        except Denied:
            return None

    with ThreadPoolExecutor(2) as pool:
        assert sum(r is not None for r in pool.map(call, range(2))) == 1
    assert sim.counters == (1, 2, 2, 2)


@pytest.mark.parametrize(
    "grant",
    [
        Grant(remaining=5),
        Grant(hz=1.0),
        Grant(queue_free=False),
        Grant(remaining=241),
        Grant(hz=float("nan")),
        Grant(deadline_ms=60001),
        Grant(io_ms=5001),
    ],
)
def test_budget_23_25_26(grant):
    sim = GroupSimulator(grant)
    with pytest.raises(Denied):
        sim.prepare(tuple("ABCDEFGH"))
    assert sim.counters == (0, 0, 0, 0)


@pytest.mark.parametrize(
    "fault",
    [
        "opcode",
        "short",
        "long",
        "sequence",
        "timeout",
        "no_data",
        "eof",
        "negative",
        "padding",
        "partial_pad",
        "extra_line",
    ],
)
def test_terminal_errors_20_21_22_39_44(fault):
    sim = GroupSimulator()
    plan = sim.prepare(tuple("CDEFGHI"))
    result = sim.send(plan, fault=fault)
    assert result.error and not result.values and sim.closed
    assert sim.counters == (1, 7, 7, 0)
    with pytest.raises(Denied):
        sim.send(plan)
    assert sim.archive.records == (result,)


def test_padded_43():
    sim = GroupSimulator()
    result = sim.send(sim.prepare(tuple("CDEFGHI")), fault="zero_pad")
    assert result.values[-1].value == 0 and len(result.values) == 7


@pytest.mark.parametrize("elapsed,good", [(100, True), (5001, False)])
def test_deadline_27_51(elapsed, good):
    sim = GroupSimulator(Grant(deadline_ms=50, remaining=2))
    r = sim.send(sim.prepare(("C", "D")), elapsed_ms=elapsed)
    assert (r.error is None) == good and len(r.values) == (2 if good else 0)
    assert sim.closed and sim.counters[1] == 2 and sim.remaining == 0
    assert r.end_ms == min(5000, elapsed)


def test_expired_before_send_36():
    sim = GroupSimulator(Grant(deadline_ms=50))
    plan = sim.prepare(("C", "D"))
    with pytest.raises(Denied):
        sim.send(plan, start_ms=50)
    assert sim.counters[0] == 0


def test_conversion_34():
    sim = GroupSimulator()
    r = sim.send(sim.prepare(("C", "D")), fault="conversion")
    assert not r.error and r.values[0].value is None and r.values[1].quality == "good"
    assert sim.counters[-1] == 1


def test_swap_35():
    sim = GroupSimulator()
    r = sim.send(sim.prepare(("A", "Z")), fault="swap")
    assert not r.error and r.values[0].value == 513


def test_no_stream_32():
    sim = GroupSimulator()
    with pytest.raises(Denied):
        sim.send(sim.prepare(("C", "D")), fault="stream")
    assert not sim.archive.records and sim.counters[0] == 0


def test_archive_28_31_38_47_50():
    sim = GroupSimulator()
    r = sim.send(sim.prepare(tuple("CDEF")))
    assert r.plan.grant.profile_revision == 1 and r.start_ms < r.end_ms
    assert r.packet_id and r.attempt_id and len(r.values) == 4
    a = sim.archive
    a.append(r)
    assert a.records == (r,)
    with pytest.raises(Denied):
        a.read()
    assert a.read(allow_incomplete=True) == (r,)
    with pytest.raises(Denied):
        a.append(replace(r, end_ms=1000))
    with pytest.raises(Denied):
        a.finish()


def test_writer_41():
    sim = GroupSimulator()
    r = sim.send(sim.prepare(("C", "D")), fault="disk")
    assert sim.closed and not sim.archive.records and r.error == "storage"
    with pytest.raises(Denied):
        sim.archive.read()


def test_missed_48():
    sim = GroupSimulator()
    sim.skip()
    assert sim.missed == 1 and sim.counters[0] == 0 and not sim.archive.records


def test_derived_29_30():
    from subaru_mcp.simulator.group.archive import Sample, difference

    right = Sample("right", 12, "degrees", "epoch", 100, "p1")
    left = replace(right, key="left", value=10, ms=120, packet="p2")
    assert difference("avcs", right, left, 20) == (2, ("p1", "p2"))
    assert difference(
        "boost",
        replace(right, key="map", unit="kPa"),
        replace(left, key="baro", unit="kPa"),
        20,
    ) == (2, ("p1", "p2"))
    for bad in (
        None,
        replace(left, ms=121),
        replace(left, epoch="old"),
        replace(left, unit="other"),
        right,
    ):
        assert difference("avcs", right, bad, 20) is None
