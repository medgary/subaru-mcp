"""Independent comparisons for Sprint 06.5, derived from archived polls only.

Nothing here calls a production calculation: summarize(), ReplaySession and the
MCP projection never shape an expected answer. The functions take plain data
read from SQLite through SQLiteReader and the JSON that came back on the wire.
"""

from collections import Counter
from math import isclose

import pytest

from subaru_mcp.collector.model import SessionState
from subaru_mcp.registry.model import Protocol
from subaru_mcp.telemetry.model import TelemetrySample

NS = 1_000_000_000
ROUGH = {f"roughness_{index}": ("count", 5) for index in range(1, 5)}
# CLI mode -> protocol on the wire, initial ID -> (unit, Hz), ID changed to 20 Hz.
MODES = {
    "obd-can": (
        "obd",
        {"rpm": ("rpm", 10), "load": ("%", 5), "coolant": ("C", 1)},
        "rpm",
    ),
    "ssm-can": ("ssm", {**ROUGH, "roughness_4": ("count", 10)}, "roughness_4"),
    "ssm-kline": ("ssm", {**ROUGH, "roughness_4": ("count", 10)}, "roughness_4"),
}


def typed(value):
    """int64 and nanoseconds travel as decimal strings; a fraction stays a number."""
    if type(value) is int:
        return {"type": "integer", "value": str(value)}
    return {"type": "real", "value": value}


def check_cursor(pages, keys, field):
    """Pages follow next_key as an inclusive lower bound, ordered, without repeats.

    Skipping is ruled out by the exact key lists the callers compare; here a page
    must only start at the first item at or after the key it was asked for.
    """
    assert keys == ["0"] + [page["next_key"] for page in pages[:-1]]
    assert pages[-1]["next_key"] is None
    assert len(set(keys)) == len(keys) and keys == sorted(keys, key=int)
    for page, key in zip(pages, keys, strict=True):
        assert page["archive_status"] == "finalized"
        positions = [int(item[field]) for item in page["items"]]
        assert positions == sorted(set(positions))
        if positions:
            assert positions[0] >= int(key)


def check_sample(item, poll):
    """One MCP sample is the archived poll, with its number type preserved."""
    record = poll.record
    assert (item["sequence"], item["revision"]) == (
        str(record.sequence),
        str(poll.revision),
    )
    assert (item["parameter_id"], item["quality"]) == (
        record.parameter_id,
        poll.quality.value,
    )
    assert item["timestamp_utc"] == record.timestamp_utc.isoformat()
    assert (item["monotonic_ns"], item["latency_ns"]) == (
        str(record.monotonic_ns),
        str(record.latency_ns),
    )
    if isinstance(record, TelemetrySample):
        assert item["value"] == typed(record.value)
        assert (item["unit"], item["failure_kind"]) == (record.unit, None)
    else:
        assert item["value"] is None
        assert (item["unit"], item["failure_kind"]) == (None, record.kind.value)


def check_event(item, event, polls):
    """One MCP window is the archived event; its context cites archived polls."""
    anchor = event.trigger.sequence
    before, after = len(event.before), len(event.after)
    assert item["trigger_sequence"] == str(anchor)
    assert (item["parameter_id"], item["unit"]) == (
        event.rule.parameter_id,
        event.rule.unit,
    )
    assert item["threshold"] == typed(event.rule.threshold)
    assert item["close_reason"] == event.close_reason
    assert (item["requested_before"], item["requested_after"]) == (
        str(event.requested_before),
        str(event.requested_after),
    )
    assert (item["before_count"], item["after_count"]) == (str(before), str(after))
    assert (item["first_sequence"], item["last_sequence"]) == (
        str(anchor - before),
        str(anchor + after),
    )
    for records, sequences in (
        (event.before, range(anchor - before, anchor)),
        (event.after, range(anchor + 1, anchor + after + 1)),
    ):
        for record, sequence in zip(records, sequences, strict=True):
            assert polls[sequence].record == record


def check_stats(actual, polls, lo, hi):
    """Compare one statistics reply with figures derived here from archived polls."""
    assert actual["archive_status"] == "finalized"
    selected = [poll for poll in polls if lo <= poll.record.sequence <= hi]
    if not selected:
        assert actual == {
            "archive_status": "finalized",
            "start_ns": None,
            "end_ns": None,
            "items": [],
        }
        return
    first, last = selected[0].record, selected[-1].record
    start, end = first.monotonic_ns - first.latency_ns, last.monotonic_ns
    assert (actual["start_ns"], actual["end_ns"]) == (str(start), str(end))
    groups = {}
    for poll in selected:
        groups.setdefault(poll.record.parameter_id, []).append(poll.record)
    # Each ID exactly once: a repeated entry would double-count a parameter.
    assert sorted(item["parameter_id"] for item in actual["items"]) == sorted(groups)
    for item in actual["items"]:
        records = groups[item["parameter_id"]]
        good = [r for r in records if isinstance(r, TelemetrySample)]
        bad = Counter(
            r.kind.value for r in records if not isinstance(r, TelemetrySample)
        )
        latencies = sorted(r.latency_ns for r in records)
        assert (item["attempts"], item["successes"]) == (
            str(len(records)),
            str(len(good)),
        )
        # Kinds are compared whatever their order on the wire; a repeated kind
        # makes the list longer than the expected one.
        assert sorted((f["kind"], f["count"]) for f in item["failures"]) == sorted(
            (kind, str(number)) for kind, number in bad.items()
        )
        for key, number in (("attempt_hz", len(records)), ("success_hz", len(good))):
            expected = number * NS / (end - start) if end > start else None
            assert (item[key] is None) == (expected is None)
            assert expected is None or isclose(item[key], expected, rel_tol=1e-12)
        # Nearest rank over all attempts: ceil(p * n) - 1, in exact integers.
        assert (item["p50_ns"], item["p95_ns"]) == (
            str(latencies[(len(records) + 1) // 2 - 1]),
            str(latencies[(95 * len(records) + 99) // 100 - 1]),
        )
        assert item["age_ns"] == (str(end - good[-1].monotonic_ns) if good else None)


def check_rates(mode, revisions):
    """Both archived profiles carry the expected tasks and intervals."""
    _, ids, changed = MODES[mode]
    initial = {name: hz for name, (_, hz) in ids.items()}
    for revision, rates in zip(
        revisions, (initial, {**initial, changed: 20}), strict=True
    ):
        assert [t.parameter_id for t in revision.tasks] == list(rates)
        assert [t.interval_ns for t in revision.tasks] == [
            NS // hz for hz in rates.values()
        ]
        assert [t.unit for t in revision.tasks] == [ids[name][0] for name in rates]


def check_archive(mode, sid, final, session, revisions, polls):
    """The archive holds revisions 0 and 1 around one boundary b."""
    protocol, _, changed = MODES[mode]
    count = int(final["committed_polls"])
    assert (session.session_id, session.protocol) == (sid, Protocol(protocol))
    assert (session.archive_status, session.collector_state) == (
        "finalized",
        SessionState.STOPPED,
    )
    assert len(polls) == count
    assert [r.revision for r in revisions] == [0, 1]
    assert (
        revisions[0].effective_from_sequence,
        revisions[0].applied_monotonic_ns,
    ) == (
        0,
        None,
    )
    check_rates(mode, revisions)
    boundary = revisions[1].effective_from_sequence
    applied = revisions[1].applied_monotonic_ns
    assert applied is not None
    assert 0 < boundary < count
    assert [p.record.sequence for p in polls] == list(range(count))
    assert [p.revision for p in polls] == [0] * boundary + [1] * (count - boundary)
    # Applied after the last poll of revision 0 ended and not after the first
    # poll of revision 1 started.
    assert polls[boundary - 1].record.monotonic_ns <= applied
    assert applied <= (
        polls[boundary].record.monotonic_ns - polls[boundary].record.latency_ns
    )
    assert changed in {p.record.parameter_id for p in polls[boundary:]}
    return boundary


def rejects(check, *args):
    """The comparison must fail on a wrong copy."""
    with pytest.raises(AssertionError):
        check(*args)
