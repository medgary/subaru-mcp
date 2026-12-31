"""Second iteration: deterministic interleavings, budgets and recovery."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event

import pytest

from subaru_mcp.simulator import group
from subaru_mcp.simulator.group import Denied, Grant, GroupSimulator
from subaru_mcp.simulator.group.archive import Sample, difference

PAIR = ("C", "D")


@pytest.mark.parametrize("reason", ["stop", "cancel", "revoked"])
@pytest.mark.parametrize("elapsed", [5000, 5001])
def test_in_flight_27_51(monkeypatch, reason, elapsed):
    original = group.exchange
    entered = Event()
    release = Event()

    def hold(plan, fault):
        entered.set()
        assert release.wait(5)
        return original(plan, fault)

    monkeypatch.setattr(group, "exchange", hold)
    sim = GroupSimulator()
    plan = sim.prepare(PAIR)
    with ThreadPoolExecutor(2) as pool:
        running = pool.submit(sim.send, plan, elapsed_ms=elapsed)
        try:
            assert entered.wait(3)

            def interrupt():
                if reason == "revoked":
                    sim.update(replace(sim.grant, revoked=True))
                else:
                    sim.stop(reason)
                sim.stop("stop")

            pool.submit(interrupt).result(timeout=2)
            assert sim.reason == reason
            with pytest.raises(Denied):
                sim.prepare(PAIR)
            with pytest.raises(Denied):
                sim.archive.finish()
        finally:
            release.set()
        r = running.result(timeout=3)
    assert r.error == ("timeout" if elapsed > 5000 else None)
    assert len(r.values) == (0 if r.error else 2)
    assert sim.closed and sim.reason == reason and sim.remaining == 238
    assert sim.archive.records == (r,)
    with pytest.raises(Denied):
        sim.send(plan)


def test_multiple_packets_28_38_47():
    sim = GroupSimulator()
    first = sim.send(sim.prepare(PAIR))
    sim.update(replace(sim.grant, profile_revision=2))
    second = sim.send(sim.prepare(PAIR), start_ms=5000)
    assert first.packet_id != second.packet_id and first.attempt_id != second.attempt_id
    assert (
        first.plan.grant.profile_revision == 1
        and second.plan.grant.profile_revision == 2
    )
    sim.archive.append(first)
    assert sim.counters == (2, 4, 4, 4)
    with pytest.raises(Denied):
        sim.archive.read()
    assert sim.archive.read(allow_incomplete=True) == (first, second)
    sim.archive.finish()
    assert sim.archive.read() == (first, second)
    with pytest.raises(Denied):
        sim.prepare(PAIR)


def test_failed_tail_31_41_47():
    sim = GroupSimulator()
    for t in (0, 5000):
        sim.send(sim.prepare(PAIR), start_ms=t)
    prefix = sim.archive.records
    r = sim.send(sim.prepare(PAIR), start_ms=10000, fault="disk")
    assert sim.closed and r.error == "storage" and len(prefix) == 2
    with pytest.raises(Denied):
        sim.archive.finish()
    with pytest.raises(Denied):
        sim.archive.read()
    assert sim.archive.read(allow_incomplete=True) == prefix


def test_gaps_48():
    sim = GroupSimulator(Grant(hz=1))
    sim.send(sim.prepare(PAIR), elapsed_ms=2100)
    assert sim.next_ms == 3000 and sim.missed == 2
    assert sim.advance(4500) == 5000
    assert sim.archive.gaps == (
        (1000, "busy"),
        (2000, "busy"),
        (3000, "late"),
        (4000, "late"),
    )
    with pytest.raises(Denied):
        sim.send(sim.prepare(PAIR), start_ms=4999)
    assert sim.counters == (1, 2, 2, 2)
    sim.send(sim.prepare(PAIR), start_ms=5000)
    assert sim.counters == (2, 4, 4, 4)


def test_exact_slot_48():
    sim = GroupSimulator(Grant(hz=1))
    sim.send(sim.prepare(PAIR), elapsed_ms=1000)
    assert sim.next_ms == 1000 and not sim.missed
    sim.send(sim.prepare(PAIR), start_ms=1000)
    assert sim.remaining == 236


def test_budget_does_not_reset_23():
    sim = GroupSimulator(Grant(remaining=5))
    sim.send(sim.prepare(("A", "Z")))
    with pytest.raises(Denied):
        sim.prepare(("A", "Z"))
    sim.send(sim.prepare(PAIR), start_ms=5000)
    assert sim.closed and sim.remaining == 0


@pytest.mark.parametrize("key", ["P48", "P49", "P50", "P51"])
def test_scoped_candidate_13(key):
    g = Grant(allowed=(key, "C"), conditional=(key,))
    sim = GroupSimulator(g)
    assert len(sim.send(sim.prepare((key, "C"))).values) == 2
    for change in (
        {"conditional": ()},
        {"allowed": ("C",)},
        {"unsupported": (key,)},
        {"identity": "wrong"},
    ):
        with pytest.raises(Denied):
            GroupSimulator(replace(g, **change)).prepare((key, "C"))


@pytest.mark.parametrize("key", ["P52", "P53", "rom", "obd", "ambiguous"])
def test_blocked_even_if_named_11_to_15(key):
    sim = GroupSimulator(Grant(allowed=(key, "C"), conditional=(key,)))
    with pytest.raises(Denied):
        sim.prepare((key, "C"))


def test_second_gate_tamper_37():
    sim = GroupSimulator()
    plan = sim.prepare(PAIR)
    object.__setattr__(plan, "positions", ((1,), (0,)))
    with pytest.raises(Denied):
        sim.send(plan)
    assert not sim.counters[0]


@pytest.mark.parametrize(
    "field,value", [("quality", "error"), ("revision", 2), ("version", "v2")]
)
def test_derived_provenance_30(field, value):
    a = Sample("map", 100, "kPa", "e", 10, "packet1")
    b = replace(a, key="baro", packet="packet2", value=90)
    assert difference("boost", a, replace(b, **{field: value}), 5) is None


def test_write_failure_during_timeout(monkeypatch):
    sim = GroupSimulator()
    original = group.exchange

    def fail(plan, fault):
        sim.archive.fail()
        return original(plan, fault)

    monkeypatch.setattr(group, "exchange", fail)
    r = sim.send(sim.prepare(PAIR), fault="timeout")
    assert r.error == "timeout" and sim.closed and sim.storage_failed
    assert not sim.archive.records


def test_expiry_stays_terminal_36():
    sim = GroupSimulator(Grant(deadline_ms=200))
    with pytest.raises(Denied):
        sim.send(sim.prepare(PAIR), start_ms=200)
    with pytest.raises(Denied):
        sim.prepare(PAIR)


def test_monotonic_first_start():
    sim = GroupSimulator()
    sim.advance(1000)
    with pytest.raises(Denied):
        sim.send(sim.prepare(PAIR), start_ms=0)
    assert not sim.counters[0]


def test_elapsed_deadline_still_records_gap():
    sim = GroupSimulator(Grant(hz=1, deadline_ms=1800))
    sim.send(sim.prepare(PAIR), elapsed_ms=2000)
    assert sim.archive.gaps == ((1000, "busy"),)
    assert sim.closed


def test_changed_profile_cannot_accelerate_or_reset_budget():
    sim = GroupSimulator(Grant(hz=1))
    sim.send(sim.prepare(PAIR))
    sim.update(replace(sim.grant, hz=0.2, profile_revision=2))
    with pytest.raises(Denied):
        sim.send(sim.prepare(PAIR), start_ms=1000)
    assert sim.counters == (1, 2, 2, 2)
    with pytest.raises(Denied):
        sim.update(replace(sim.grant, remaining=400))


@pytest.mark.parametrize(
    "changes",
    [
        {"hz": 0.0},
        {"hz": float("nan")},
        {"remaining": None},
        {"deadline_ms": True},
        {"revoked": True},
    ],
)
def test_bad_initial_skip_rejected_without_gap(changes):
    sim = GroupSimulator(Grant(**changes))
    with pytest.raises(Denied):
        sim.skip()
    assert not sim.archive.gaps


def test_two_fresh_requests_no_cached_grant():
    sim = GroupSimulator()
    first = sim.prepare(PAIR)
    sim.send(first)
    sim.update(replace(sim.grant, allowed=("C",), grant_revision=2))
    with pytest.raises(Denied):
        sim.prepare(PAIR)
    with pytest.raises(Denied):
        sim.send(first, start_ms=5000)
    assert sim.counters == (1, 2, 2, 2)


def test_one_missing_explicit_candidate():
    sim = GroupSimulator(Grant(allowed=("P48", "P49"), conditional=("P48",)))
    with pytest.raises(Denied):
        sim.prepare(("P48", "P49"))
    assert not sim.counters[0]


def test_conflicting_redelivery_closes_session():
    sim = GroupSimulator()
    r = sim.send(sim.prepare(PAIR))
    with pytest.raises(Denied):
        sim.archive.append(replace(r, values=()))
    assert sim.closed and sim.archive.records == (r,)
