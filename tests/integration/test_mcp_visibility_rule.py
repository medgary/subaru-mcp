"""M17-M18. Public rule state and evidence for empty event pages."""

import asyncio
import json
import sqlite3

import pytest
from mcp_metadata_helpers import LocalPeer
from mcp_visibility_helpers import (
    assert_events_match_archive,
    assert_samples_match_archive,
    error_text,
    rewrite_success_payload,
    status_via_mcp,
    wait_status,
)
from sprint06_oracle import check_cursor
from test_mcp_stdio import success
from test_recording_service import blocked, service, until
from test_sprint_06_integration_final import walk
from test_sqlite_persistence import (
    SESSION,
    event_at,
    profile,
    sample,
    terminal,
)

from subaru_mcp.collector.model import SessionConfig
from subaru_mcp.recording import _run
from subaru_mcp.recording._simulator import SimulatorProfile
from subaru_mcp.registry.model import Protocol
from subaru_mcp.replay import ReplaySession
from subaru_mcp.simulator.server import SimulatorServer
from subaru_mcp.storage.sqlite import SQLiteReader, SQLiteStore
from subaru_mcp.telemetry.capture import ThresholdRule
from subaru_mcp.telemetry.model import TelemetrySample

pytestmark = pytest.mark.asyncio

READY_NO_EVENT = ThresholdRule("rpm", "rpm", 5000)
UNAVAILABLE = ThresholdRule("rpm", "%", 500)
REACHABLE = ThresholdRule("rpm", "rpm", 500)


def _number(typed: dict[str, object]) -> int | float:
    value = typed["value"]
    assert isinstance(value, str | float | int)
    return int(value) if typed["type"] == "integer" else float(value)


def _other_value_below(typed: dict[str, object], threshold: float) -> dict[str, object]:
    original = _number(typed)
    replacement: int | float = 1 if original != 1 else 0
    assert replacement < threshold
    return {
        "type": typed["type"],
        "value": str(replacement) if typed["type"] == "integer" else float(replacement),
    }


async def _walk_events_from(
    client,
    tools,
    sid,
    start,
    limit,
    bound,
    **filters,
):
    """Follow get_events cursors from an explicit inclusive lower bound."""
    pages, keys, key = [], [], start
    while key is not None:
        assert len(keys) < bound, "cursor does not advance"
        page = success(
            await client.call(
                "get_events",
                session_id=sid,
                from_trigger_sequence=key,
                limit=limit,
                **filters,
            ),
            tools["get_events"],
        )
        pages.append(page)
        keys.append(key)
        key = page["next_key"]
    assert keys == [start] + [page["next_key"] for page in pages[:-1]]
    assert pages[-1]["next_key"] is None
    assert len(set(keys)) == len(keys) and keys == sorted(keys, key=int)
    assert all(isinstance(key, str) and key.isdecimal() for key in keys)
    assert all(page["archive_status"] == "finalized" for page in pages)
    return pages, keys


async def test_m17_1_idle_and_delayed_discovery_keep_rule_null(tmp_path, monkeypatch):
    async with service(tmp_path / "delayed.db", rule=READY_NO_EVENT) as svc:
        client = LocalPeer(svc, extended=True)
        await client.ready()
        tools = await client.tools()
        idle = await status_via_mcp(client, tools)
        assert idle["state"] == "idle"
        assert idle["rule_status"] is None
        assert idle["failure_category"] is None
        assert idle["active_tasks"] is None

        entered, release = asyncio.Event(), asyncio.Event()
        original = _run.discover

        async def delayed(*args, **kwargs):
            entered.set()
            await release.wait()
            return await original(*args, **kwargs)

        monkeypatch.setattr(_run, "discover", delayed)
        start = asyncio.create_task(svc.start_logging("local"))
        try:
            await asyncio.wait_for(entered.wait(), 10)
            starting = await status_via_mcp(client, tools)
            assert starting["state"] == "starting"
            assert starting["rule_status"] is None
            assert starting["failure_category"] is None
            assert starting["active_tasks"] is None
        finally:
            release.set()
        sid = await asyncio.wait_for(start, 10)
        running = await wait_status(client, tools, lambda s: s["state"] == "running")
        assert running["rule_status"] == "ready"
        assert running["failure_category"] is None
        assert running["active_tasks"] is not None
        await svc.stop_logging(sid)


async def test_m17_1_starting_after_capture_shows_actual_code(tmp_path, monkeypatch):
    async with service(tmp_path / "capture.db", rule=READY_NO_EVENT) as svc:
        client = LocalPeer(svc, extended=True)
        await client.ready()
        tools = await client.tools()
        async with blocked(monkeypatch, "start_session") as (gate, _):
            start = asyncio.create_task(svc.start_logging("local"))
            try:
                await asyncio.wait_for(gate.entered.wait(), 10)
                starting = await status_via_mcp(client, tools)
                assert starting["state"] == "starting"
                assert starting["rule_status"] == "ready"
                assert starting["failure_category"] is None
                assert starting["active_tasks"] is None
            finally:
                gate.release.set()
            sid = await asyncio.wait_for(start, 10)
        running = await wait_status(client, tools, lambda s: s["state"] == "running")
        assert running["rule_status"] == "ready"
        assert running["failure_category"] is None
        await svc.stop_logging(sid)


@pytest.mark.parametrize("stage", ["discovery", "preparation"])
async def test_m17_1_failure_before_capture_keeps_rule_null(
    tmp_path, monkeypatch, stage
):
    if stage == "discovery":

        async def reject_discovery(*args, **kwargs):
            raise RuntimeError("discovery failed")

        monkeypatch.setattr(_run, "discover", reject_discovery)
    else:

        def reject_schedule(self, catalog, now):
            raise RuntimeError("schedule failed")

        monkeypatch.setattr(SimulatorProfile, "schedule", reject_schedule)
    async with service(tmp_path / f"{stage}.db", rule=READY_NO_EVENT) as svc:
        client = LocalPeer(svc, extended=True)
        await client.ready()
        tools = await client.tools()
        reply = await client.call("start_logging", profile_id="local")
        assert reply["result"]["isError"]
        failed = await wait_status(client, tools, lambda s: s["state"] == "failed")
        assert failed["rule_status"] is None
        assert failed["failure_category"] == (
            "discovery" if stage == "discovery" else "unknown"
        )
        assert failed["active_tasks"] is None
        assert failed["archive_status"] is None


@pytest.mark.parametrize(
    "rule,expected",
    [
        (None, "disabled"),
        (UNAVAILABLE, "unavailable"),
        (READY_NO_EVENT, "ready"),
    ],
    ids=["disabled", "unavailable", "ready"],
)
async def test_m17_2_rule_status_running_and_stopped(tmp_path, rule, expected):
    async with service(tmp_path / "rule.db", rule=rule) as svc:
        client = LocalPeer(svc, extended=True)
        await client.ready()
        tools = await client.tools()
        sid = await svc.start_logging("local")
        await until(svc, lambda s: s.committed_polls > 0)
        running = await status_via_mcp(client, tools)
        assert running["state"] == "running"
        assert running["rule_status"] == expected
        assert running["failure_category"] is None
        assert running["active_tasks"] is not None
        assert await svc.stop_logging(sid) == "stopped"
        stopped = await status_via_mcp(client, tools)
        assert stopped["state"] == "stopped"
        assert stopped["rule_status"] == expected
        assert stopped["failure_category"] is None
        assert stopped["active_tasks"] is None


async def test_m17_3_disable_keeps_ready_and_new_run_starts_null(tmp_path, monkeypatch):
    async with service(tmp_path / "run.db", rule=READY_NO_EVENT) as svc:
        client = LocalPeer(svc, extended=True)
        await client.ready()
        tools = await client.tools()
        sid = await svc.start_logging("local")
        await until(svc, lambda s: s.committed_polls > 0)
        accepted = await client.call(
            "configure_logging",
            session_id=sid,
            expected_revision="0",
            overrides=[{"parameter_id": "rpm", "enabled": False}],
        )
        assert success(accepted, tools["configure_logging"]) == {
            "accepted": True,
            "revision": "0",
        }
        await until(svc, lambda s: s.committed_revision == 1 and not s.pending)
        empty = await status_via_mcp(client, tools)
        assert empty["active_tasks"] == []
        assert empty["rule_status"] == "ready"
        assert empty["failure_category"] is None

        owner = svc._run.owner
        assert owner is not None
        calls = 0
        original = owner.configuration_snapshot

        def counted():
            nonlocal calls
            calls += 1
            return original()

        with monkeypatch.context() as patch:
            patch.setattr(owner, "configuration_snapshot", counted)
            one = await status_via_mcp(client, tools)
        assert calls == 1
        assert one["active_tasks"] == [] and one["rule_status"] == "ready"

        assert await svc.stop_logging(sid) == "stopped"
        stopped = await status_via_mcp(client, tools)
        assert stopped["state"] == "stopped"
        assert stopped["rule_status"] == "ready"
        assert stopped["active_tasks"] is None

        entered, release = asyncio.Event(), asyncio.Event()
        original_discover = _run.discover

        async def delayed_discovery(*args, **kwargs):
            entered.set()
            await release.wait()
            return await original_discover(*args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(_run, "discover", delayed_discovery)
            start = asyncio.create_task(svc.start_logging("local"))
            try:
                await asyncio.wait_for(entered.wait(), 10)
                starting = await status_via_mcp(client, tools)
                assert starting["state"] == "starting"
                assert starting["rule_status"] is None
                assert starting["failure_category"] is None
                assert starting["active_tasks"] is None
            finally:
                release.set()
            second = await asyncio.wait_for(start, 10)
        assert second != sid
        fresh = await wait_status(client, tools, lambda s: s["state"] == "running")
        assert fresh["rule_status"] == "ready"
        assert fresh["failure_category"] is None
        assert fresh["active_tasks"] is not None
        await svc.stop_logging(second)


async def test_m18_1_empty_pages_differ_only_by_rule_state(tmp_path):
    cases = [
        ("disabled", None, None),
        ("unavailable", UNAVAILABLE, None),
        ("ready", READY_NO_EVENT, 5000),
    ]
    seen = []
    for name, rule, threshold in cases:
        path = tmp_path / f"{name}.db"
        async with service(path, rule=rule) as svc:
            client = LocalPeer(svc, extended=True)
            await client.ready()
            tools = await client.tools()
            sid = await svc.start_logging("local")
            await until(svc, lambda s: s.committed_polls >= 3)
            running = await status_via_mcp(client, tools)
            assert running["state"] == "running" and running["rule_status"] == name
            await svc.stop_logging(sid)
            final = await status_via_mcp(client, tools)
            assert final["state"] == "stopped"
            assert final["rule_status"] == name
            assert final["failure_category"] is None
            assert final["archive_status"] == "finalized"
            with SQLiteReader(path) as archive:
                stored = archive.read_session(sid)
                polls = list(archive.read_polls(sid))
                events = list(archive.read_events(sid))
            assert stored.archive_status == "finalized"
            assert len(polls) == int(final["committed_polls"])
            assert events == []
            assert_events_match_archive([], events, polls)

            event_pages, event_keys = await walk(
                client,
                tools,
                "get_events",
                "from_trigger_sequence",
                sid,
                1,
                len(polls) + 2,
            )
            check_cursor(event_pages, event_keys, "trigger_sequence")
            page = event_pages[0]
            assert page["archive_status"] == "finalized"
            assert page["items"] == [] and page["next_key"] is None
            assert len(event_pages) == 1
            assert_events_match_archive(
                [item for event_page in event_pages for item in event_page["items"]],
                events,
                polls,
            )
            seen.append((name, page["items"], page["next_key"]))

            sample_pages, sample_keys = await walk(
                client,
                tools,
                "query_samples",
                "from_sequence",
                sid,
                2,
                len(polls) + 2,
            )
            check_cursor(sample_pages, sample_keys, "sequence")
            assert len(sample_pages) > 1, "small limit must continue through next_key"
            samples = [
                item for sample_page in sample_pages for item in sample_page["items"]
            ]
            assert_samples_match_archive(samples, polls)

            selected = [poll for poll in polls if poll.record.parameter_id == "rpm"]
            rpm_pages, rpm_keys = await walk(
                client,
                tools,
                "query_samples",
                "from_sequence",
                sid,
                1,
                len(selected) + 2,
                parameter_id="rpm",
            )
            check_cursor(rpm_pages, rpm_keys, "sequence")
            rpm_samples = [item for rpm_page in rpm_pages for item in rpm_page["items"]]
            assert_samples_match_archive(rpm_samples, selected)

            if name == "ready":
                assert threshold is not None
                good = [
                    poll
                    for poll in selected
                    if isinstance(poll.record, TelemetrySample)
                    and poll.quality.value == "good"
                ]
                assert good, "ready rule needs real successful archived rpm samples"
                assert rpm_samples
                for poll in good:
                    assert poll.record.unit == "rpm"
                    assert poll.record.value < threshold
    assert [name for name, _, _ in seen] == ["disabled", "unavailable", "ready"]
    pages = {(json.dumps(items), next_key) for _, items, next_key in seen}
    assert pages == {(json.dumps([]), None)}


async def test_m18_2_event_boundaries_filters_and_positive_control(tmp_path):
    path = tmp_path / "events.db"
    async with service(path, rule=REACHABLE) as svc:
        client = LocalPeer(svc, extended=True)
        await client.ready()
        tools = await client.tools()
        sid = await svc.start_logging("local")
        await until(svc, lambda s: s.committed_polls >= 12)
        await svc.stop_logging(sid)
        final = await status_via_mcp(client, tools)
        assert final["state"] == "stopped"
        assert final["rule_status"] == "ready"
        assert final["archive_status"] == "finalized"

        with SQLiteReader(path) as archive:
            stored = archive.read_session(sid)
            polls = list(archive.read_polls(sid))
            events = list(archive.read_events(sid))
        assert stored.archive_status == "finalized"
        assert len(polls) == int(final["committed_polls"])
        assert polls and events

        sample_pages, sample_keys = await walk(
            client,
            tools,
            "query_samples",
            "from_sequence",
            sid,
            2,
            len(polls) + 2,
        )
        check_cursor(sample_pages, sample_keys, "sequence")
        samples = [
            item for sample_page in sample_pages for item in sample_page["items"]
        ]
        assert_samples_match_archive(samples, polls)

        pages, keys = await walk(
            client,
            tools,
            "get_events",
            "from_trigger_sequence",
            sid,
            1,
            len(events) + 2,
        )
        check_cursor(pages, keys, "trigger_sequence")
        positive = [item for page in pages for item in page["items"]]
        assert_events_match_archive(positive, events, polls)
        first = positive[0]
        assert (first["parameter_id"], first["unit"]) == ("rpm", "rpm")
        threshold = first["threshold"]
        assert _number(threshold) == 500

        foreign_events = [
            event for event in events if event.rule.parameter_id == "load"
        ]
        assert foreign_events == []
        foreign_pages, foreign_keys = await walk(
            client,
            tools,
            "get_events",
            "from_trigger_sequence",
            sid,
            1,
            len(events) + 2,
            parameter_id="load",
        )
        check_cursor(foreign_pages, foreign_keys, "trigger_sequence")
        foreign = [item for page in foreign_pages for item in page["items"]]
        assert foreign == []
        assert foreign_pages[0]["next_key"] is None
        assert_events_match_archive(foreign, foreign_events, polls)

        rpm_events = [event for event in events if event.rule.parameter_id == "rpm"]
        rpm_pages, rpm_keys = await walk(
            client,
            tools,
            "get_events",
            "from_trigger_sequence",
            sid,
            1,
            len(rpm_events) + 2,
            parameter_id="rpm",
        )
        check_cursor(rpm_pages, rpm_keys, "trigger_sequence")
        exact = [item for page in rpm_pages for item in page["items"]]
        assert_events_match_archive(exact, rpm_events, polls)

        last = events[-1].trigger.sequence
        tail = [event for event in events if event.trigger.sequence >= last]
        assert tail == [events[-1]]
        inclusive_pages, inclusive_keys = await _walk_events_from(
            client,
            tools,
            sid,
            str(last),
            1,
            len(tail) + 2,
        )
        assert inclusive_keys == [str(last)]
        inclusive = [item for page in inclusive_pages for item in page["items"]]
        assert_events_match_archive(inclusive, tail, polls)

        after_events = [event for event in events if event.trigger.sequence >= last + 1]
        assert after_events == []
        after_pages, after_keys = await _walk_events_from(
            client,
            tools,
            sid,
            str(last + 1),
            1,
            2,
        )
        assert after_keys == [str(last + 1)]
        after = [item for page in after_pages for item in page["items"]]
        assert after == []
        assert after_pages[0]["next_key"] is None
        assert_events_match_archive(after, after_events, polls)


async def test_m18_2_multiple_events_continue_through_next_key(tmp_path):
    path = tmp_path / "synthetic.sqlite"
    first, second, third, fourth = (sample(i, value=10 + i) for i in range(4))
    full = event_at(first, after=(second,), requested_after=1)
    second_window = event_at(third, after=(fourth,), requested_after=1)
    with SQLiteStore(path) as store:
        store.start_session(SessionConfig(SESSION, Protocol.OBD), profile(Protocol.OBD))
        store.append_poll(first, revision=0)
        store.append_poll(second, revision=0, event=full)
        store.append_poll(third, revision=0)
        store.append_poll(fourth, revision=0, event=second_window)
        store.finish_session(terminal())
    with SQLiteReader(path) as archive:
        stored = archive.read_session(SESSION)
        polls = list(archive.read_polls(SESSION))
        events = list(archive.read_events(SESSION))
    assert stored.archive_status == "finalized"
    assert len(events) > 1
    with ReplaySession(path, SESSION) as replay:
        client = LocalPeer(replay, extended=True)
        await client.ready()
        tools = await client.tools()
        pages, keys = await walk(
            client,
            tools,
            "get_events",
            "from_trigger_sequence",
            SESSION,
            1,
            len(events) + 2,
        )
        check_cursor(pages, keys, "trigger_sequence")
        assert len(pages) > 1, "multiple archived windows require continuation"
        assert keys == ["0"] + [str(event.trigger.sequence) for event in events[1:]]
        assert all(isinstance(key, str) and key.isdecimal() for key in keys)
        actual = [item for page in pages for item in page["items"]]
        assert_events_match_archive(actual, events, polls)


@pytest.mark.parametrize("tamper", ["value", "row"])
async def test_m18_1_archive_comparison_rejects_tampered_samples(tmp_path, tamper):
    path = tmp_path / "tampered-samples.db"
    async with service(path, rule=READY_NO_EVENT) as svc:
        client = LocalPeer(svc, extended=True)
        await client.ready()
        tools = await client.tools()
        sid = await svc.start_logging("local")
        await until(svc, lambda s: s.committed_polls >= 4)
        await svc.stop_logging(sid)
        with SQLiteReader(path) as archive:
            polls = list(archive.read_polls(sid))
        selected = [poll for poll in polls if poll.record.parameter_id == "rpm"]
        assert len(selected) >= 2

        reply = await client.call(
            "query_samples", session_id=sid, parameter_id="rpm", limit=2
        )
        valid = success(reply, tools["query_samples"])
        assert len(valid["items"]) == 2
        assert_samples_match_archive(valid["items"], selected[:2])

        if tamper == "value":
            typed_value = valid["items"][0]["value"]
            assert typed_value is not None
            replacement = _other_value_below(typed_value, 5000)

            def mutate(data):
                data["items"][0]["value"] = replacement

            changed_reply = rewrite_success_payload(reply, mutate)
        else:

            def mutate(data):
                data["items"].pop(0)

            changed_reply = rewrite_success_payload(reply, mutate)

        changed = success(changed_reply, tools["query_samples"])
        assert changed["items"] != valid["items"]
        if tamper == "value":
            with pytest.raises(AssertionError):
                assert_samples_match_archive(changed["items"], selected[:2])
        else:
            assert len(changed["items"]) == 1
            with pytest.raises(AssertionError, match="sample count differs"):
                assert_samples_match_archive(changed["items"], selected[:2])


@pytest.mark.parametrize("tamper", ["trigger", "row"])
async def test_m18_2_archive_comparison_rejects_tampered_events(tmp_path, tamper):
    path = tmp_path / "tampered-events.db"
    async with service(path, rule=REACHABLE) as svc:
        client = LocalPeer(svc, extended=True)
        await client.ready()
        tools = await client.tools()
        sid = await svc.start_logging("local")
        await until(svc, lambda s: s.committed_polls >= 12)
        await svc.stop_logging(sid)
        with SQLiteReader(path) as archive:
            polls = list(archive.read_polls(sid))
            events = list(archive.read_events(sid))
        assert events

        reply = await client.call("get_events", session_id=sid, limit=1)
        valid = success(reply, tools["get_events"])
        assert len(valid["items"]) == 1
        assert_events_match_archive(valid["items"], events[:1], polls)

        if tamper == "trigger":
            shifted = str(events[0].trigger.sequence + 1)

            def mutate(data):
                data["items"][0]["trigger_sequence"] = shifted

            changed_reply = rewrite_success_payload(reply, mutate)
        else:

            def mutate(data):
                data["items"].pop(0)

            changed_reply = rewrite_success_payload(reply, mutate)

        changed = success(changed_reply, tools["get_events"])
        assert changed["items"] != valid["items"]
        if tamper == "trigger":
            with pytest.raises(AssertionError):
                assert_events_match_archive(changed["items"], events[:1], polls)
        else:
            assert changed["items"] == []
            with pytest.raises(AssertionError, match="event count differs"):
                assert_events_match_archive(changed["items"], events[:1], polls)


async def test_m18_3_active_recording_cannot_be_read_as_empty(tmp_path):
    async with service(tmp_path / "active.db", rule=READY_NO_EVENT) as svc:
        client = LocalPeer(svc, extended=True)
        await client.ready()
        tools = await client.tools()
        sid = await svc.start_logging("local")
        await until(svc, lambda s: s.committed_polls > 0)
        running = await status_via_mcp(client, tools)
        assert running["state"] == "running"
        assert running["rule_status"] == "ready"
        assert running["failure_category"] is None
        reply = await client.call("get_events", session_id=sid, limit=50)
        assert error_text(reply) == "archive_unavailable"
        await svc.stop_logging(sid)


async def test_m18_3_failed_finalized_is_readable_but_still_failed(
    tmp_path, monkeypatch
):
    send = SimulatorServer._send_response

    async def disconnect(server, writer, *args):
        if server.commands.count("010C") == 2:
            writer.close()
            return
        await send(server, writer, *args)

    monkeypatch.setattr(SimulatorServer, "_send_response", disconnect)
    async with service(tmp_path / "failed.db", rule=READY_NO_EVENT) as svc:
        client = LocalPeer(svc, extended=True)
        await client.ready()
        tools = await client.tools()
        sid = await svc.start_logging("local")
        failed = await wait_status(client, tools, lambda s: s["state"] == "failed")
        assert failed["rule_status"] == "ready"
        assert failed["failure_category"] == "collection"
        assert failed["archive_status"] == "finalized"
        assert failed["active_tasks"] is None
        page = success(
            await client.call("get_events", session_id=sid, limit=50),
            tools["get_events"],
        )
        assert page["archive_status"] == "finalized"
        assert page["items"] == []
        samples = success(
            await client.call("query_samples", session_id=sid, limit=100),
            tools["query_samples"],
        )
        assert samples["items"], "confirmed samples survive the transport failure"
        assert failed["failure_category"] == "collection"


async def test_m18_3_incomplete_archive_is_unavailable(tmp_path, monkeypatch):
    append = SQLiteStore.append_poll

    def reject(store, record, **kwargs):
        if record.sequence == 1:
            raise sqlite3.OperationalError("disk unavailable")
        return append(store, record, **kwargs)

    monkeypatch.setattr(SQLiteStore, "append_poll", reject)
    async with service(tmp_path / "incomplete.db", rule=READY_NO_EVENT) as svc:
        client = LocalPeer(svc, extended=True)
        await client.ready()
        tools = await client.tools()
        sid = await svc.start_logging("local")
        failed = await wait_status(client, tools, lambda s: s["state"] == "failed")
        assert failed["failure_category"] == "storage"
        assert failed["archive_status"] == "incomplete"
        reply = await client.call("get_events", session_id=sid, limit=50)
        assert error_text(reply) == "archive_unavailable"
