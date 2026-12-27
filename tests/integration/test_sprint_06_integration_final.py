"""06.5: record through stdio, then verify from SQLite and a separate Replay process."""

import asyncio
import hashlib
import json
import re
from dataclasses import replace

import pytest
from jsonschema import Draft202012Validator
from sprint06_oracle import (
    MODES,
    check_archive,
    check_cursor,
    check_event,
    check_rates,
    check_sample,
    check_stats,
    rejects,
)
from test_mcp_stdio import ALL, READ, peer, success
from test_sqlite_persistence import (
    SESSION,
    event_at,
    failure,
    profile,
    sample,
    terminal,
)

from subaru_mcp.collector.model import SessionConfig, SessionState
from subaru_mcp.registry.model import Protocol
from subaru_mcp.storage.sqlite import SQLiteReader, SQLiteStore
from subaru_mcp.telemetry.capture import ThresholdRule
from subaru_mcp.telemetry.model import TelemetrySample
from subaru_mcp.telemetry.quality import FailureKind

pytestmark = pytest.mark.asyncio

RIGHTS = "read,control,configure"
CODES = {
    "archive_unavailable",
    "busy",
    "forbidden",
    "invalid_profile",
    "limit_exceeded",
    "revision_conflict",
    "wrong_session",
}
# Fragments that exist only in the synthetic archive: failure reasons and the
# raw OBD response. Neither may be part of a reply.
PRIVATE = (
    "Нет данных",
    "канал",
    "вторая строка",
    "SYNTHETIC",
    "410C0000",
    "quoted",
    "unicode θ",
)
SAFE = (
    "state",
    "revision",
    "pending",
    "committed_revision",
    "committed_polls",
    "archive_status",
)


def _safe(status):
    return {key: status[key] for key in SAFE}


def _no_private_text(reply):
    # Covers the structured copy, the text copy and every error message.
    text = json.dumps(reply, ensure_ascii=False)
    assert not any(part in text for part in PRIVATE), "archive text leaked"


async def invoke(client, tools, name, **arguments):
    reply = await client.call(name, **arguments)
    _no_private_text(reply)
    return success(reply, tools[name])


def failure_code(reply):
    """A rejected call reports one stable code and nothing else."""
    _no_private_text(reply)
    if "error" in reply:
        assert set(reply["error"]) == {"code", "message"}
        return f"rpc-{reply['error']['code']}"
    result = reply["result"]
    (block,) = result["content"]
    assert result["isError"] is True and "structuredContent" not in result
    assert block["type"] == "text" and block["text"] in CODES
    return block["text"]


async def await_status(client, tools, mode, stage, ready, *, timeout=20.0):
    """Poll get_status until ready(status). A timeout reports safe fields only."""
    status = None
    try:
        async with asyncio.timeout(timeout):
            while status is None or not ready(status):
                status = await invoke(client, tools, "get_status")
                if ready(status):
                    break
                if status["state"] in {"failed", "stopping", "stopped"}:
                    break
                await asyncio.sleep(0.02)
    except TimeoutError:
        last = _safe(status) if status else "no status"
        raise AssertionError(f"{mode}: timed out at {stage}: {last}") from None
    assert ready(status), f"{mode}: {stage} unreachable: {_safe(status)}"
    return status


async def walk(client, tools, tool, field, sid, limit, bound, **filters):
    """Follow next_key as an inclusive lower bound until it is null.

    The number of pages is bounded by the archive size, so a cursor that never
    reaches null fails instead of looping.
    """
    pages, keys, key = [], [], "0"
    while key is not None:
        assert len(keys) < bound, "cursor does not advance"
        pages.append(
            await invoke(
                client,
                tools,
                tool,
                session_id=sid,
                limit=limit,
                **{field: key},
                **filters,
            )
        )
        keys.append(key)
        key = pages[-1]["next_key"]
    return pages, keys


async def record(mode, path):
    """Start, configure and stop one simulator session through stdio only."""
    protocol, ids, changed = MODES[mode]
    async with asyncio.timeout(90):
        async with peer(
            ["--archive", str(path), "--simulator", mode, "--allow", RIGHTS]
        ) as client:
            await client.ready()
            tools = await client.tools()
            assert len(tools) == 8 and set(tools) == ALL
            for tool in tools.values():
                for schema in (tool["inputSchema"], tool["outputSchema"]):
                    Draft202012Validator.check_schema(schema)
                    assert schema["additionalProperties"] is False
            caps = await invoke(client, tools, "get_capabilities")
            assert (caps["mode"], caps["discovered"], caps["archive_status"]) == (
                "simulator",
                False,
                None,
            )
            assert set(caps["operations"]) == ALL
            assert {p["parameter_id"]: p["status"] for p in caps["parameters"]} == (
                dict.fromkeys(ids, "unknown")
            )
            assert await invoke(client, tools, "get_status") == {
                "session_id": None,
                "protocol": None,
                "state": "idle",
                "revision": None,
                "pending": False,
                "committed_revision": None,
                "committed_polls": "0",
                "archive_status": None,
            }
            assert not path.exists(), "the process alone opened an archive"

            started = await invoke(client, tools, "start_logging", profile_id="local")
            sid = started["session_id"]
            assert started["state"] == "running"
            assert re.fullmatch(r"[0-9a-f]{12}4[0-9a-f]{3}[89ab][0-9a-f]{15}", sid)

            base = await await_status(
                client,
                tools,
                mode,
                "revision 0 committed",
                lambda s: (
                    s["committed_revision"] == "0" and int(s["committed_polls"]) >= 1
                ),
            )
            assert (base["session_id"], base["protocol"], base["state"]) == (
                sid,
                protocol,
                "running",
            )
            assert (base["revision"], base["pending"], base["archive_status"]) == (
                "0",
                False,
                "open",
            )
            caps = await invoke(client, tools, "get_capabilities")
            assert caps["discovered"] is True
            found = {
                p["parameter_id"]: (p["unit"], p["status"]) for p in caps["parameters"]
            }
            assert found == {
                name: (unit, "supported") for name, (unit, _) in ids.items()
            }
            if protocol == "obd":
                assert not any(name.startswith("roughness") for name in found)

            # An ID of the other protocol is rejected before anything is queued.
            foreign = "roughness_4" if protocol == "obd" else "rpm"
            rejected = await client.call(
                "configure_logging",
                session_id=sid,
                expected_revision="0",
                overrides=[{"parameter_id": foreign, "enabled": True}],
            )
            assert failure_code(rejected) == "invalid_profile"
            unchanged = await invoke(client, tools, "get_status")
            assert (
                unchanged["state"],
                unchanged["revision"],
                unchanged["committed_revision"],
                unchanged["pending"],
            ) == ("running", "0", "0", False)

            accepted = await invoke(
                client,
                tools,
                "configure_logging",
                session_id=sid,
                expected_revision="0",
                overrides=[{"parameter_id": changed, "target_hz": 20}],
            )
            assert accepted == {"accepted": True, "revision": "0"}
            applied = await await_status(
                client,
                tools,
                mode,
                "revision 1 committed",
                lambda s: (
                    s["revision"] == s["committed_revision"] == "1" and not s["pending"]
                ),
            )
            grown = await await_status(
                client,
                tools,
                mode,
                "polls under revision 1",
                lambda s: (
                    int(s["committed_polls"])
                    >= int(applied["committed_polls"]) + 4 * len(ids)
                ),
            )
            assert int(grown["committed_polls"]) > int(applied["committed_polls"])

            stopped = await invoke(client, tools, "stop_logging", session_id=sid)
            assert stopped == {"state": "stopped", "archive_status": "finalized"}
            final = await invoke(client, tools, "get_status")
            assert (
                final["session_id"],
                final["protocol"],
                final["state"],
                final["revision"],
                final["committed_revision"],
                final["pending"],
                final["archive_status"],
            ) == (sid, protocol, "stopped", "1", "1", False, "finalized")
            # Polls keep running between the two observations; stop freezes the count.
            assert int(final["committed_polls"]) >= int(grown["committed_polls"])
            process = client.process
    # Leaving peer() sends EOF and asserts exit code 0 with empty stderr.
    assert process.returncode == 0
    return sid, final


async def replay(mode, path, sid, run):
    """A new process reads the same file; nothing is sent to a car."""
    protocol, ids, changed = MODES[mode]
    polls, boundary = run["polls"], run["boundary"]
    count = len(polls)
    stats = {}
    async with asyncio.timeout(60):
        async with peer(["--archive", str(path), "--session", sid]) as client:
            await client.ready()
            tools = await client.tools()
            assert len(tools) == 5 and set(tools) == READ
            # The recorder's UUID4 is published unchanged; the archive label is
            # not shown for any other format.
            assert await invoke(client, tools, "get_status") == {
                "session_id": sid,
                "protocol": protocol,
                "state": "stopped",
                "revision": "1",
                "pending": False,
                "committed_revision": "1",
                "committed_polls": str(count),
                "archive_status": "finalized",
            }
            caps = await invoke(client, tools, "get_capabilities")
            assert (caps["mode"], caps["discovered"], caps["archive_status"]) == (
                "replay",
                True,
                "finalized",
            )
            assert set(caps["operations"]) == READ
            assert {
                p["parameter_id"]: (p["unit"], p["status"]) for p in caps["parameters"]
            } == {name: (unit, "historical") for name, (unit, _) in ids.items()}
            hidden = (
                ("start_logging", {"profile_id": "local"}),
                ("stop_logging", {"session_id": sid}),
                (
                    "configure_logging",
                    {
                        "session_id": sid,
                        "expected_revision": "1",
                        "overrides": [{"parameter_id": changed, "target_hz": 20}],
                    },
                ),
            )
            for name, arguments in hidden:
                assert failure_code(await client.call(name, **arguments)) == "forbidden"

            first = await invoke(
                client, tools, "query_samples", session_id=sid, limit=2
            )
            pages, keys = await walk(
                client, tools, "query_samples", "from_sequence", sid, 2, count // 2 + 2
            )
            # Repeating a page returns the same answer.
            assert first == pages[0]
            assert first == await invoke(
                client, tools, "query_samples", session_id=sid, limit=2
            )
            check_cursor(pages, keys, "sequence")
            assert keys == [str(k) for k in range(0, count, 2)]
            samples = [item for page in pages for item in page["items"]]
            assert len(samples) == count
            for item, poll in zip(samples, polls, strict=True):
                check_sample(item, poll)

            # The same polls through the parameter filter, one sample per page.
            selected = [p for p in polls if p.record.parameter_id == changed]
            pages, keys = await walk(
                client,
                tools,
                "query_samples",
                "from_sequence",
                sid,
                1,
                count + 1,
                parameter_id=changed,
            )
            check_cursor(pages, keys, "sequence")
            assert keys == ["0"] + [str(p.record.sequence) for p in selected[1:]]
            by_sequence = {item["sequence"]: item for item in samples}
            for page, poll in zip(pages, selected, strict=True):
                assert page["items"] == [by_sequence[str(poll.record.sequence)]]

            # The stock profile has no rule. Both archives are compared: empty.
            pages, keys = await walk(
                client,
                tools,
                "get_events",
                "from_trigger_sequence",
                sid,
                1,
                count + 1,
            )
            check_cursor(pages, keys, "trigger_sequence")
            assert keys == ["0"] and pages[0]["items"] == [] and run["events"] == []
            assert await invoke(client, tools, "get_events", session_id=sid) == {
                "archive_status": "finalized",
                "next_key": None,
                "items": [],
            }

            for lo, hi in ((0, count - 1), (boundary, count - 1), (count, count)):
                stats[lo, hi] = await invoke(
                    client,
                    tools,
                    "get_stats",
                    session_id=sid,
                    from_sequence=str(lo),
                    to_sequence=str(hi),
                )
                check_stats(stats[lo, hi], polls, lo, hi)
            process = client.process
    assert process.returncode == 0
    return samples, stats


def check_sensitivity(run, samples, stats):
    """Wrong copies of values, page keys and revisions must fail the checks."""
    mode, sid, final, polls, revisions = (
        run["mode"],
        run["sid"],
        run["final"],
        run["polls"],
        run["revisions"],
    )
    assert stats and stats[0, len(polls) - 1]["items"]
    item, poll = next(
        (s, p) for s, p in zip(samples, polls, strict=True) if s["value"] is not None
    )
    other = "real" if item["value"]["type"] == "integer" else "integer"
    for wrong in (
        {**item, "value": {**item["value"], "type": other}},
        {**item, "value": None},
        {**item, "revision": "1"},
        {**item, "sequence": "1"},
        {**item, "latency_ns": item["latency_ns"] + "0"},
        {**item, "unit": None},
        {**item, "quality": "missing"},
    ):
        rejects(check_sample, wrong, poll)
    rejects(check_sample, item, replace(poll, revision=1))
    rejects(check_sample, {**samples[-1], "revision": "0"}, polls[-1])
    boundary = run["boundary"]
    for wrong in (
        [revisions[0], replace(revisions[1], revision=2)],
        [replace(revisions[0], effective_from_sequence=1), revisions[1]],
    ):
        rejects(check_archive, mode, sid, final, run["session"], wrong, polls)
    rejects(
        check_archive,
        mode,
        sid,
        final,
        run["session"],
        revisions,
        polls[:boundary] + [replace(p, revision=0) for p in polls[boundary:]],
    )
    rejects(check_rates, mode, [revisions[0], replace(revisions[1], tasks=())])
    page = {"archive_status": "finalized", "items": [item], "next_key": "0"}
    rejects(check_cursor, [page, page], ["0", "0"], "sequence")
    rejects(check_cursor, [page, {**page, "next_key": None}], ["0", "1"], "sequence")
    # The second page was asked for "1" but starts at the sequence "0" already sent.
    rejects(
        check_cursor,
        [{**page, "next_key": "1"}, {**page, "next_key": None}],
        ["0", "1"],
        "sequence",
    )
    full = stats[0, len(polls) - 1]
    rejects(check_stats, {**full, "start_ns": "0"}, polls, 0, len(polls) - 1)
    rejects(
        check_stats,
        {**full, "items": full["items"][1:]},
        polls,
        0,
        len(polls) - 1,
    )
    # Each wrong copy must differ from the real value: a zero latency is real on
    # a coarse host clock (see tests/unit/repro_system_clock_resolution.py).
    first = full["items"][0]
    # Found by the 06.5 review: a repeated parameter and an invented failure
    # kind must both fail.
    rejects(
        check_stats,
        {**full, "items": [*full["items"], dict(first)]},
        polls,
        0,
        len(polls) - 1,
    )
    invented = {**first, "failures": [{"kind": "timeout", "count": "1"}]}
    rejects(
        check_stats,
        {**full, "items": [invented, *full["items"][1:]]},
        polls,
        0,
        len(polls) - 1,
    )
    for field in ("attempts", "p50_ns", "p95_ns"):
        broken = {**first, field: "1" if first[field] == "0" else "0"}
        rejects(
            check_stats,
            {**full, "items": [broken, *full["items"][1:]]},
            polls,
            0,
            len(polls) - 1,
        )
    broken = {**first, "age_ns": "0" if first["age_ns"] is None else None}
    rejects(
        check_stats,
        {**full, "items": [broken, *full["items"][1:]]},
        polls,
        0,
        len(polls) - 1,
    )


def check_released(tmp_path, path, digest):
    """No writer, journal or reader handle survives around the closed archive."""
    assert hashlib.sha256(path.read_bytes()).hexdigest() == digest
    assert [entry.name for entry in tmp_path.iterdir()] == [path.name]
    moved = path.with_name("moved.sqlite")
    path.rename(moved)
    moved.rename(path)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == digest


@pytest.mark.parametrize("mode", list(MODES))
async def test_a20_record_then_replay(tmp_path, mode):
    from subaru_mcp.mcp.__main__ import simulator as profile_for

    protocol, _, changed = MODES[mode]
    # Each variant launches its own process with its own transport code and file.
    assert profile_for(mode).code == ("6" if mode != "ssm-kline" else "3")
    path = tmp_path / "recorded.sqlite"
    sid, final = await record(mode, path)

    with SQLiteReader(path) as reader:
        run = {
            "mode": mode,
            "sid": sid,
            "final": final,
            "session": reader.read_session(sid),
            "revisions": list(reader.read_revisions(sid)),
            "polls": list(reader.read_polls(sid)),
            "events": list(reader.read_events(sid)),
        }
    assert len(run["polls"]) == int(final["committed_polls"]) > 0
    assert {p.record.session_id for p in run["polls"]} == {sid}
    if protocol == "obd":
        # No Roughness task or measurement reached the OBD archive.
        assert not any(
            t.parameter_id.startswith("roughness")
            for r in run["revisions"]
            for t in r.tasks
        )
        assert not any(
            p.record.parameter_id.startswith("roughness") for p in run["polls"]
        )
    run["boundary"] = check_archive(
        mode, sid, final, run["session"], run["revisions"], run["polls"]
    )
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    samples, stats = await replay(mode, path, sid, run)
    check_sensitivity(run, samples, stats)
    check_released(tmp_path, path, digest)

    # Zero is a measured number, never a missing value. Both stock protocols
    # yield reals (ObdReading.value and convert_u8 are float); healthy SSM
    # roughness is always 0. The integer wire type is covered by the synthetic
    # archive and test_a19_redacted_replay.
    assert {item["value"]["type"] for item in samples} == {"real"}
    if protocol == "ssm":
        assert all(item["value"] == {"type": "real", "value": 0.0} for item in samples)
    else:
        assert all(item["value"]["value"] > 0 for item in samples)
    polls = run["polls"]
    failures = sum(not isinstance(p.record, TelemetrySample) for p in polls)
    print(
        f"A20 {mode}: transport code {profile_for(mode).code}, polls {len(polls)}, "
        f"b {run['boundary']}, changed {changed} in revision 1 "
        f"{sum(p.record.parameter_id == changed for p in polls[run['boundary'] :])}, "
        f"failures {failures}, events {len(run['events'])}, "
        f"samples compared {len(samples)}, "
        f"value types {sorted({item['value']['type'] for item in samples})}, "
        f"stats ranges {sorted(stats)}"
    )


def _failed(sequence, kind):
    """A failure of the given kind; its reason must never reach the wire."""
    if kind is FailureKind.TIMEOUT:
        return replace(
            failure(sequence, kind=kind), reason='Таймаут "канала"\nSYNTHETIC_SECRET'
        )
    return failure(sequence, kind=kind)


@pytest.fixture(
    params=[FailureKind.NO_DATA, FailureKind.TIMEOUT], ids=["no_data", "timeout"]
)
def windows(tmp_path, request):
    """Deterministic archive with two failure kinds, a full and a partial window.

    The failure inside the full window has the requested kind; the task names
    NO_DATA. The other kind sits before the trigger, outside every window, so
    the statistics of every variant carry two kinds of failure.
    """
    kind = request.param
    other_kind = (
        FailureKind.TIMEOUT if kind is FailureKind.NO_DATA else FailureKind.NO_DATA
    )
    path = tmp_path / "windows.sqlite"
    rule = ThresholdRule("rpm", "rpm", 8.5)
    other = replace(sample(0), parameter_id="coolant", unit="C", value=212.5)
    early = _failed(1, other_kind)
    first = sample(2, value=10)
    missing = replace(_failed(3, kind), latency_ns=70)
    last = sample(4, value=12)
    full = replace(event_at(first, after=(missing,), requested_after=1), rule=rule)
    partial = replace(
        event_at(
            last, before=(missing,), requested_after=2, close_reason="session_ended"
        ),
        rule=rule,
    )
    initial = profile(Protocol.OBD)
    with SQLiteStore(path) as store:
        store.start_session(SessionConfig(SESSION, Protocol.OBD), initial)
        for record in (other, early, first, missing):
            store.append_poll(
                record, revision=0, event=full if record is missing else None
            )
        # The last trigger is polled under a reduced profile: rpm only.
        store.append_revision(
            SESSION,
            revision=1,
            tasks=initial[:1],
            effective_from_sequence=4,
            applied_monotonic_ns=1300,
        )
        store.append_poll(last, revision=1)
        store.finish_session(
            replace(terminal(), state=SessionState.FAILED, failure_reason="synthetic"),
            event=partial,
        )
    return path, (other, early, first, missing, last), full, partial


async def test_a20_synthetic_windows_and_failures(tmp_path, windows):
    path, records, full, partial = windows
    kind = full.after[0].kind
    other_kind = (
        FailureKind.TIMEOUT if kind is FailureKind.NO_DATA else FailureKind.NO_DATA
    )
    with SQLiteReader(path) as reader:
        session = reader.read_session(SESSION)
        revisions = list(reader.read_revisions(SESSION))
        polls = list(reader.read_polls(SESSION))
        events = list(reader.read_events(SESSION))
    assert (session.archive_status, session.collector_state) == (
        "finalized",
        SessionState.FAILED,
    )
    assert [poll.record for poll in polls] == list(records)
    assert [poll.revision for poll in polls] == [0, 0, 0, 0, 1]
    assert events == [full, partial]
    assert [(r.revision, r.effective_from_sequence) for r in revisions] == [
        (0, 0),
        (1, 4),
    ]
    assert [t.parameter_id for t in revisions[0].tasks] == ["rpm", "coolant"]
    assert revisions[1].tasks == revisions[0].tasks[:1]
    digest = hashlib.sha256(path.read_bytes()).hexdigest()

    async with asyncio.timeout(60):
        async with peer(["--archive", str(path), "--session", SESSION]) as client:
            await client.ready()
            tools = await client.tools()
            assert len(tools) == 5 and set(tools) == READ
            status = await invoke(client, tools, "get_status")
            # The archive label stays local: a non-UUID label gets a fresh public ID.
            wire = status.pop("session_id")
            assert wire != SESSION and re.fullmatch(r"[0-9a-f]{32}", wire)
            assert status == {
                "protocol": "obd",
                "state": "failed",
                "revision": "1",
                "pending": False,
                "committed_revision": "1",
                "committed_polls": "5",
                "archive_status": "finalized",
            }
            caps = await invoke(client, tools, "get_capabilities")
            assert caps["mode"] == "replay" and caps["discovered"] is True
            assert {
                p["parameter_id"]: (p["unit"], p["status"]) for p in caps["parameters"]
            } == {"rpm": ("rpm", "historical"), "coolant": ("C", "historical")}
            for name, arguments in (
                ("start_logging", {"profile_id": "local"}),
                ("stop_logging", {"session_id": wire}),
                (
                    "configure_logging",
                    {"session_id": wire, "expected_revision": "1", "overrides": []},
                ),
            ):
                assert failure_code(await client.call(name, **arguments)) == "forbidden"

            pages, keys = await walk(
                client, tools, "query_samples", "from_sequence", wire, 1, 7
            )
            check_cursor(pages, keys, "sequence")
            assert keys == ["0", "1", "2", "3", "4"]
            samples = [item for page in pages for item in page["items"]]
            for item, poll in zip(samples, polls, strict=True):
                check_sample(item, poll)
            assert samples[0]["value"] == {"type": "real", "value": 212.5}
            assert samples[2]["value"] == {"type": "integer", "value": "10"}
            assert samples[4]["value"] == {"type": "integer", "value": "12"}
            # Both failures travel as a kind without a value and without a reason.
            assert samples[1]["value"] is None
            assert samples[1]["failure_kind"] == other_kind.value
            assert samples[3]["value"] is None
            assert samples[3]["failure_kind"] == kind.value

            pages, keys = await walk(
                client, tools, "get_events", "from_trigger_sequence", wire, 1, 6
            )
            check_cursor(pages, keys, "trigger_sequence")
            # One window per page: the cursor moves from the full to the partial one.
            assert keys == ["0", "4"]
            assert [len(page["items"]) for page in pages] == [1, 1]
            for page, event in zip(pages, (full, partial), strict=True):
                check_event(page["items"][0], event, polls)
            both = await invoke(client, tools, "get_events", session_id=wire)
            assert both["items"] == [page["items"][0] for page in pages]
            assert both["next_key"] is None
            assert (
                await invoke(
                    client,
                    tools,
                    "get_events",
                    session_id=wire,
                    parameter_id="coolant",
                )
            )["items"] == []

            stats = {}
            for lo, hi in ((0, 4), (0, 0), (1, 1), (3, 3), (1, 3), (5, 5)):
                stats[lo, hi] = await invoke(
                    client,
                    tools,
                    "get_stats",
                    session_id=wire,
                    from_sequence=str(lo),
                    to_sequence=str(hi),
                )
                check_stats(stats[lo, hi], polls, lo, hi)
            assert [item["parameter_id"] for item in stats[0, 4]["items"]] == [
                "coolant",
                "rpm",
            ]
            for lo, single, latency in ((1, other_kind, 35), (3, kind, 70)):
                (only,) = stats[lo, lo]["items"]
                assert (only["attempts"], only["successes"]) == ("1", "0")
                assert only["failures"] == [{"kind": single.value, "count": "1"}]
                assert only["age_ns"] is None and only["success_hz"] == 0.0
                assert only["p50_ns"] == only["p95_ns"] == str(latency)
            # Two kinds of failure for one parameter inside a single range.
            (mixed,) = stats[1, 3]["items"]
            assert (mixed["attempts"], mixed["successes"]) == ("3", "1")
            assert len(mixed["failures"]) == 2
            assert {f["kind"]: f["count"] for f in mixed["failures"]} == {
                kind.value: "1",
                other_kind.value: "1",
            }
            process = client.process
    assert process.returncode == 0
    check_released(tmp_path, path, digest)

    # Sensitivity of the independent comparisons, on copies only.
    rejects(
        check_sample,
        {**samples[0], "value": {"type": "integer", "value": "212"}},
        polls[0],
    )
    rejects(
        check_sample,
        {**samples[0], "value": {"type": "real", "value": 212.0}},
        polls[0],
    )
    for index in (1, 3):
        rejects(
            check_sample,
            {**samples[index], "failure_kind": "decode_error"},
            polls[index],
        )
        rejects(
            check_sample,
            {**samples[index], "value": {"type": "integer", "value": "0"}},
            polls[index],
        )
    rejects(check_sample, {**samples[4], "revision": "0"}, polls[4])
    item = pages[0]["items"][0]
    for wrong in (
        {**item, "threshold": {"type": "real", "value": 8.0}},
        {**item, "close_reason": "session_ended"},
        {**item, "after_count": "0"},
        {**item, "first_sequence": "0"},
        {**item, "last_sequence": "4"},
    ):
        rejects(check_event, wrong, full, polls)
    # The same window with a context record that differs from the archived poll.
    rejects(
        check_event,
        item,
        replace(full, after=(replace(polls[3].record, latency_ns=71),)),
        polls,
    )
    rejects(
        check_event, item, replace(full, rule=ThresholdRule("rpm", "rpm", 8)), polls
    )
    (only,) = stats[3, 3]["items"]
    rejects(
        check_stats,
        {**stats[3, 3], "items": [{**only, "age_ns": "0"}]},
        polls,
        3,
        3,
    )
    rejects(check_stats, stats[5, 5], polls, 0, 0)
    # Found by the 06.5 review: a repeated parameter must fail, the order of
    # failure kinds must not matter, and a repeated kind must fail.
    # The copy is the rpm row of this very range, identical in every figure, so
    # only the repeated ID can make the comparison reject it.
    whole = stats[0, 4]
    rpm = next(item for item in whole["items"] if item["parameter_id"] == "rpm")
    rejects(check_stats, {**whole, "items": [*whole["items"], dict(rpm)]}, polls, 0, 4)
    check_stats(
        {**stats[1, 3], "items": [{**mixed, "failures": mixed["failures"][::-1]}]},
        polls,
        1,
        3,
    )
    rejects(
        check_stats,
        {
            **stats[1, 3],
            "items": [
                {**mixed, "failures": [*mixed["failures"], mixed["failures"][0]]}
            ],
        },
        polls,
        1,
        3,
    )
    rejects(
        check_stats,
        {
            **stats[1, 3],
            "items": [{**mixed, "failures": [{"kind": kind.value, "count": "2"}]}],
        },
        polls,
        1,
        3,
    )
    empty = {"archive_status": "finalized", "items": [], "next_key": None}
    rejects(
        check_cursor,
        [empty, {**empty, "next_key": "0"}],
        ["0", "0"],
        "trigger_sequence",
    )
    print(
        f"A20 synthetic archive [{kind.value}]: 5 polls, failures {other_kind.value} "
        f"and {kind.value}, 2 events (window_filled at 2, session_ended at 4), "
        f"stats ranges {sorted(stats)}, SHA256 unchanged"
    )
