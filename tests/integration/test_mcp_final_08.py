"""M25–M27. Sprint 08.4 end-to-end, stdio order, and measured context."""

import asyncio
import json
import os
import subprocess
import sys
from collections.abc import Callable
from contextlib import suppress
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import pytest
from jsonschema import Draft202012Validator
from mcp_metadata_helpers import expected_tasks
from mcp_scenarios_helpers import expected_value, service_for
from mcp_visibility_helpers import (
    assert_events_match_archive,
    assert_samples_match_archive,
    rewrite_success_payload,
)
from sprint06_oracle import check_archive, check_cursor, check_stats
from test_mcp_scenarios_trigger import (
    _assert_archive_matches_expected_events,
    _expected_capture_events,
)
from test_mcp_stdio import ALL, MAX, READ, Peer, peer, success
from test_recording_service import until
from test_sprint_06_integration_final import await_status, invoke, walk
from test_sqlite_persistence import profile, sample, terminal

from subaru_mcp.collector.model import SessionConfig, SessionState
from subaru_mcp.registry.model import Protocol
from subaru_mcp.storage.sqlite import SQLiteReader, SQLiteStore
from subaru_mcp.telemetry.capture import DiagnosticCapture, ThresholdRule
from subaru_mcp.telemetry.model import TelemetrySample

pytestmark = pytest.mark.asyncio

RIGHTS = "read,control,configure"
EXTENDED = frozenset({"active_tasks", "rule_status", "failure_category"})
M25_CASES: list[tuple[str, str, str, str, int, str]] = [
    ("obd-can", "healthy", "rpm", "rpm", 3500, "rpm"),
    (
        "ssm-can",
        "multiple_cylinder_misfire",
        "roughness_1",
        "count",
        8,
        "roughness_4",
    ),
    ("ssm-kline", "p0304_hot_load", "roughness_4", "count", 8, "roughness_4"),
]
CONTEXT_SESSION = "11111111111141118111111111111111"


def _background_tasks() -> set[asyncio.Task[Any]]:
    current = asyncio.current_task()
    return {
        task for task in asyncio.all_tasks() if task is not current and not task.done()
    }


def _validate_tool_schemas(tools: dict[str, Any]) -> None:
    for tool in tools.values():
        for schema in (tool["inputSchema"], tool["outputSchema"]):
            Draft202012Validator.check_schema(schema)


def _clear_before_history(data: dict[str, Any]) -> None:
    item = data["items"][0]
    item["before_count"] = "0"
    item["first_sequence"] = item["trigger_sequence"]


def _assert_full_window_tamper_rejected(
    raw_events: dict[str, Any],
    tool: dict[str, Any],
    polls: list[Any],
    events: list[Any],
    expected: list[dict[str, Any]],
) -> None:
    assert len(events) == 1
    assert len(raw_events["result"]["structuredContent"]["items"]) == 1
    assert expected[0]["before"]
    cleared = replace(events[0], before=())
    assert not cleared.before
    changed = success(rewrite_success_payload(raw_events, _clear_before_history), tool)
    assert changed["items"][0]["before_count"] == "0"
    assert (
        changed["items"][0]["first_sequence"] == changed["items"][0]["trigger_sequence"]
    )
    # The old Replay-to-archive comparison trusts the internally consistent copy.
    assert_events_match_archive(changed["items"], [cleared], polls)
    # The independent calculation still expects the historical prefix.
    with pytest.raises(AssertionError):
        _assert_archive_matches_expected_events([cleared], expected)


async def _check_replay_pages(
    replay: Peer,
    replay_tools: dict[str, Any],
    sid: str,
    polls: list[Any],
    events: list[Any],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Compare all samples and the single event with the source archive."""
    sample_pages, sample_keys = await walk(
        replay,
        replay_tools,
        "query_samples",
        "from_sequence",
        sid,
        7,
        len(polls) + 2,
    )
    check_cursor(sample_pages, sample_keys, "sequence")
    replay_samples = [item for page in sample_pages for item in page["items"]]
    assert_samples_match_archive(replay_samples, polls)
    event_pages, event_keys = await walk(
        replay,
        replay_tools,
        "get_events",
        "from_trigger_sequence",
        sid,
        50,
        len(events) + 2,
    )
    check_cursor(event_pages, event_keys, "trigger_sequence")
    assert event_keys == ["0"]
    replay_events = [item for page in event_pages for item in page["items"]]
    assert_events_match_archive(replay_events, events, polls)
    raw_events = await replay.call("get_events", session_id=sid, limit=50)
    assert success(raw_events, replay_tools["get_events"])["items"] == replay_events
    return replay_events, raw_events


@pytest.mark.parametrize("mode,scenario,rule_id,unit,threshold,changed", M25_CASES)
async def test_m25_1_three_modes_profile_change_stop_and_new_replay(
    tmp_path: Path,
    mode: str,
    scenario: str,
    rule_id: str,
    unit: str,
    threshold: int,
    changed: str,
) -> None:
    path = tmp_path / f"{mode}-m25.sqlite"
    args = [
        "--archive",
        str(path),
        "--simulator",
        mode,
        "--allow",
        RIGHTS,
        "--diagnostic-metadata",
        "--scenario",
        scenario,
        "--scenario-step",
        "2",
        "--trigger",
        rule_id,
        unit,
        str(threshold),
    ]
    async with peer(args) as client:
        await client.ready()
        tools = await client.tools()
        assert set(tools) == ALL
        idle = await await_status(
            client, tools, mode, "idle", lambda status: status["state"] == "idle"
        )
        assert idle["active_tasks"] is None
        assert idle["rule_status"] is None
        assert idle["failure_category"] is None

        started = await invoke(client, tools, "start_logging", profile_id="local")
        sid = started["session_id"]
        assert started["state"] == "running"
        running = await await_status(
            client,
            tools,
            mode,
            "window and revision 0",
            lambda status: (
                status["state"] == "running"
                and status["committed_revision"] == "0"
                and not status["pending"]
                and int(status["committed_polls"]) >= 50
            ),
            timeout=30.0,
        )
        assert running["active_tasks"] == expected_tasks(mode)
        assert running["rule_status"] == "ready"
        assert running["failure_category"] is None
        caps = await invoke(client, tools, "get_capabilities")
        assert {
            (item["parameter_id"], item["status"], item["reason_code"])
            for item in caps["parameters"]
        } == {
            (task["parameter_id"], "supported", "bit_set")
            for task in expected_tasks(mode)
        }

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
            lambda status: (
                status["state"] == "running"
                and status["revision"] == status["committed_revision"] == "1"
                and not status["pending"]
            ),
            timeout=30.0,
        )
        assert applied["active_tasks"] == expected_tasks(mode, changed=True)
        assert applied["rule_status"] == "ready"
        grown = await await_status(
            client,
            tools,
            mode,
            "polls under revision 1",
            lambda status: (
                status["committed_revision"] == "1"
                and int(status["committed_polls"])
                >= int(applied["committed_polls"]) + 4 * len(expected_tasks(mode))
            ),
            timeout=30.0,
        )
        assert int(grown["committed_polls"]) > 50

        stopped = await invoke(client, tools, "stop_logging", session_id=sid)
        assert stopped == {"state": "stopped", "archive_status": "finalized"}
        final = await invoke(client, tools, "get_status")
        assert final["session_id"] == sid
        assert final["state"] == "stopped"
        assert final["revision"] == final["committed_revision"] == "1"
        assert final["pending"] is False
        assert final["archive_status"] == "finalized"
        assert final["active_tasks"] is None
        assert final["rule_status"] == "ready"
        assert final["failure_category"] is None

    with SQLiteReader(path) as reader:
        session = reader.read_session(sid)
        revisions = list(reader.read_revisions(sid))
        polls = list(reader.read_polls(sid))
        events = list(reader.read_events(sid))
    expected_events = _expected_capture_events(
        polls,
        parameter_id=rule_id,
        unit=unit,
        threshold=threshold,
    )
    assert len(expected_events) == 1
    assert expected_events[0]["close_reason"] == "window_filled"
    assert len(expected_events[0]["before"]) == 8
    assert len(expected_events[0]["after"]) == 8
    _assert_archive_matches_expected_events(events, expected_events)
    assert len(polls) == int(final["committed_polls"])
    check_archive(mode, sid, final, session, revisions, polls)
    for poll in polls:
        record = poll.record
        assert isinstance(record, TelemetrySample)
        assert record.value == expected_value(
            scenario, 2, record.sequence, record.parameter_id
        )
    assert len(events) == 1
    event = events[0]
    assert (
        event.rule.parameter_id,
        event.rule.unit,
        event.rule.threshold,
    ) == (rule_id, unit, threshold)
    assert event.close_reason == "window_filled"
    assert len(event.after) == 8
    assert event.trigger.value >= threshold

    async with peer(["--archive", str(path), "--session", sid]) as replay:
        await replay.ready()
        replay_tools = await replay.tools()
        assert set(replay_tools) == READ
        schemas = json.dumps(replay_tools)
        assert all(key not in schemas for key in EXTENDED)
        public_status = await invoke(replay, replay_tools, "get_status")
        assert public_status == {
            key: value for key, value in final.items() if key not in EXTENDED
        }
        assert all(key not in public_status for key in EXTENDED)
        public_caps = await invoke(replay, replay_tools, "get_capabilities")
        assert all(
            item["status"] == "historical" and "reason_code" not in item
            for item in public_caps["parameters"]
        )
        assert {item["parameter_id"] for item in public_caps["parameters"]} == {
            task["parameter_id"] for task in expected_tasks(mode)
        }
        _, raw_events = await _check_replay_pages(
            replay, replay_tools, sid, polls, events
        )
        _assert_full_window_tamper_rejected(
            raw_events,
            replay_tools["get_events"],
            polls,
            events,
            expected_events,
        )
        stats = await invoke(
            replay,
            replay_tools,
            "get_stats",
            session_id=sid,
            from_sequence="0",
            to_sequence=str(len(polls) - 1),
        )
        check_stats(stats, polls, 0, len(polls) - 1)


def _assert_partial_window_tamper_rejected(
    raw_events: dict[str, Any],
    tool: dict[str, Any],
    polls: list[Any],
    events: list[Any],
    expected: list[dict[str, Any]],
    rule: ThresholdRule,
) -> None:
    assert len(events) == 1
    assert len(raw_events["result"]["structuredContent"]["items"]) == 1
    original = events[0]
    assert 0 < len(original.after) < original.requested_after
    assert expected[0]["close_reason"] == "session_ended"

    changed_rule = replace(original, rule=replace(rule, threshold=7))

    def rewrite_threshold(data: dict[str, Any]) -> None:
        data["items"][0]["threshold"] = {"type": "integer", "value": "7"}

    changed_page = success(rewrite_success_payload(raw_events, rewrite_threshold), tool)
    assert_events_match_archive(changed_page["items"], [changed_rule], polls)
    with pytest.raises(AssertionError, match="configured rule"):
        _assert_configured_rule(changed_rule.rule, rule)

    changed_reason = replace(original, close_reason="window_filled")

    def rewrite_reason(data: dict[str, Any]) -> None:
        data["items"][0]["close_reason"] = "window_filled"

    reason_page = success(rewrite_success_payload(raw_events, rewrite_reason), tool)
    assert_events_match_archive(reason_page["items"], [changed_reason], polls)
    with pytest.raises(AssertionError):
        _assert_archive_matches_expected_events([changed_reason], expected)

    trimmed = replace(original, after=original.after[:-1])
    anchor = trimmed.trigger.sequence
    assert len(trimmed.after) < len(expected[0]["after"])

    def rewrite_tail(data: dict[str, Any]) -> None:
        item = data["items"][0]
        item["after_count"] = str(len(trimmed.after))
        item["last_sequence"] = str(anchor + len(trimmed.after))

    tail_page = success(rewrite_success_payload(raw_events, rewrite_tail), tool)
    assert_events_match_archive(tail_page["items"], [trimmed], polls)
    with pytest.raises(AssertionError):
        _assert_archive_matches_expected_events([trimmed], expected)


def _assert_configured_rule(actual: ThresholdRule, configured: ThresholdRule) -> None:
    assert actual == configured, "event differs from configured rule"


async def _finish_stop(stop: asyncio.Task[str], timeout: float = 10) -> str:
    try:
        done, _ = await asyncio.wait({stop}, timeout=timeout)
        if not done:
            raise TimeoutError("partial recording stop timed out")
        return stop.result()
    finally:
        if not stop.done():
            stop.cancel()
            await asyncio.wait({stop}, timeout=1)
        if stop.done() and not stop.cancelled():
            stop.exception()


async def test_m25_1_stop_timeout_cancels_pending_task() -> None:
    async def stalled() -> str:
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    stop = asyncio.create_task(stalled())
    with pytest.raises(TimeoutError, match="partial recording stop timed out"):
        await asyncio.wait_for(_finish_stop(stop, timeout=0.05), 2)
    assert stop.cancelled()


_PARTIAL_RULE = ThresholdRule("roughness_1", "count", 8)


async def _record_partial(path: Path) -> str:
    original = DiagnosticCapture.on_record
    state: dict[str, bool] = {"triggered": False, "gated": False}
    entered, release = asyncio.Event(), asyncio.Event()

    async def observe(capture: DiagnosticCapture, record: Any) -> None:
        if state["triggered"] and not state["gated"]:
            state["gated"] = True
            entered.set()
            await asyncio.wait_for(release.wait(), 10)
        had_window = capture._window is not None
        await original(capture, record)
        if not had_window and capture._window is not None:
            state["triggered"] = True

    before_tasks = _background_tasks()
    async with service_for(
        path,
        "ssm-can",
        scenario="multiple_cylinder_misfire",
        step=2,
        rule=_PARTIAL_RULE,
    ) as svc:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(DiagnosticCapture, "on_record", observe)
            stop: asyncio.Task[str] | None = None
            try:
                sid = await svc.start_logging("local")
                await asyncio.wait_for(entered.wait(), 10)
                stop = asyncio.create_task(svc.stop_logging(sid))
                await until(svc, lambda status: status.state == "stopping")
            finally:
                release.set()
                if stop is not None:
                    stopped = await _finish_stop(stop)
            assert stop is not None and stopped == "stopped"
        final = await svc.get_status()
        assert final.archive_status == "finalized"
    await asyncio.sleep(0)
    assert _background_tasks() <= before_tasks
    return str(sid)


_RECORD_PARTIAL = """
import asyncio, sys
from pathlib import Path
sys.path[:0] = ["tests/unit", "tests/integration"]
from test_mcp_final_08 import _record_partial
print(asyncio.run(_record_partial(Path(sys.argv[1]))))
"""


async def test_m25_1_partial_window_session_ended_survives_new_replay(
    tmp_path: Path,
) -> None:
    path = tmp_path / "partial-window.db"
    before_tasks = _background_tasks()
    # RecordingService._stop may defer cancellation. Bound the entire recorder
    # lifetime, including __aexit__ and asyncio.run shutdown, outside its loop.
    result = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-c", _RECORD_PARTIAL, str(path)],
        cwd=Path(__file__).resolve().parents[2],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=40,
    )
    assert result.returncode == 0 and not result.stderr, result.stderr
    sid = result.stdout.decode("ascii").strip()
    assert sid

    with SQLiteReader(path) as reader:
        session = reader.read_session(sid)
        polls = list(reader.read_polls(sid))
        events = list(reader.read_events(sid))
    assert session.archive_status == "finalized"
    expected = _expected_capture_events(
        polls,
        parameter_id="roughness_1",
        unit="count",
        threshold=8,
    )
    assert len(events) == len(expected) == 1
    event = events[0]
    _assert_configured_rule(event.rule, _PARTIAL_RULE)
    assert event.close_reason == "session_ended"
    assert expected[0]["close_reason"] == "session_ended"
    assert event.requested_before == event.requested_after == 8
    assert 0 < len(event.before) <= event.requested_before
    assert 0 < len(event.after) < event.requested_after
    _assert_archive_matches_expected_events(events, expected)

    async with peer(["--archive", str(path), "--session", sid]) as replay:
        await replay.ready()
        replay_tools = await replay.tools()
        assert set(replay_tools) == READ
        schemas = json.dumps(replay_tools)
        assert all(key not in schemas for key in EXTENDED)
        public_status = await invoke(replay, replay_tools, "get_status")
        assert public_status["session_id"] == sid
        assert public_status["state"] == "stopped"
        assert public_status["archive_status"] == "finalized"
        assert all(key not in public_status for key in EXTENDED)
        replay_events, raw_events = await _check_replay_pages(
            replay, replay_tools, sid, polls, events
        )
        assert len(replay_events) == 1
        replay_event = replay_events[0]
        assert replay_event["close_reason"] == "session_ended"
        assert replay_event["requested_after"] == "8"
        assert int(replay_event["after_count"]) == len(event.after) < 8
        assert replay_event["before_count"] == str(len(event.before))
        assert replay_event["first_sequence"] == str(
            event.trigger.sequence - len(event.before)
        )
        assert replay_event["last_sequence"] == str(
            event.trigger.sequence + len(event.after)
        )
        _assert_partial_window_tamper_rejected(
            raw_events,
            replay_tools["get_events"],
            polls,
            events,
            expected,
            _PARTIAL_RULE,
        )
    await asyncio.sleep(0)
    assert _background_tasks() <= before_tasks


_SLOW_START = """\
import asyncio
import os
import runpy
import sys
from pathlib import Path

from subaru_mcp.recording.service import RecordingService

marker = Path(os.environ["HQ01_M26_ENTERED"])
release = Path(os.environ["HQ01_M26_RELEASE"])
original_start = RecordingService.start_logging

async def delayed_start(self, profile_id):
    marker.write_text("entered", encoding="utf-8")
    async with asyncio.timeout(15):
        while not release.exists():
            await asyncio.sleep(0.005)
    return await original_start(self, profile_id)

RecordingService.start_logging = delayed_start
sys.argv = ["subaru_mcp.mcp", *sys.argv[1:]]
runpy.run_module("subaru_mcp.mcp", run_name="__main__")
"""


async def _wait_for_file(path: Path) -> None:
    async with asyncio.timeout(10.0):
        while not path.exists():
            await asyncio.sleep(0.005)


def _tool_frame(ident: int, name: str, arguments: dict[str, Any]) -> bytes:
    return json.dumps(
        {
            "jsonrpc": "2.0",
            "id": ident,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
        separators=(",", ":"),
    ).encode("utf-8")


def _cancel_frame(ident: int) -> bytes:
    return json.dumps(
        {
            "jsonrpc": "2.0",
            "method": "notifications/cancelled",
            "params": {
                "requestId": ident,
                "reason": "synthetic cancellation probe",
            },
        },
        separators=(",", ":"),
    ).encode("utf-8")


async def _close_start_process(
    process: asyncio.subprocess.Process,
    reader: asyncio.Task[None] | None,
) -> None:
    # Never depend on another write to the failed barrier path. The success
    # path has already observed normal exit and drained both streams.
    try:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
            await asyncio.wait_for(process.wait(), 5)
    finally:
        if reader is not None:
            reader.cancel()
            with suppress(asyncio.CancelledError):
                await reader


async def _check_serial_start(
    tmp_path: Path,
) -> None:
    marker = tmp_path / "start-entered"
    release = tmp_path / "release-start"
    archive = tmp_path / "start.db"
    environment = os.environ.copy()
    environment["HQ01_M26_ENTERED"] = str(marker)
    environment["HQ01_M26_RELEASE"] = str(release)
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        _SLOW_START,
        "--archive",
        str(archive),
        "--simulator",
        "obd-can",
        "--allow",
        RIGHTS,
        "--diagnostic-metadata",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=environment,
        limit=MAX + 32,
    )
    assert process.stdin is not None
    assert process.stdout is not None
    assert process.stderr is not None
    stdin, stdout, stderr = process.stdin, process.stdout, process.stderr
    client = Peer(process)
    reader: asyncio.Task[None] | None = None
    lines: asyncio.Queue[bytes] = asyncio.Queue()
    try:
        await client.ready()
        tools = await client.tools()
        _validate_tool_schemas(tools)
        assert {"start_logging", "get_status"} <= set(tools)

        async def pump() -> None:
            while line := await stdout.readline():
                await lines.put(line)

        reader = asyncio.create_task(pump())
        stdin.write(_tool_frame(101, "start_logging", {"profile_id": "local"}) + b"\n")
        await stdin.drain()
        await _wait_for_file(marker)
        stdin.write(_cancel_frame(101) + b"\n")
        stdin.write(_tool_frame(102, "get_status", {}) + b"\n")
        await stdin.drain()

        with pytest.raises(TimeoutError):
            await asyncio.wait_for(lines.get(), 0.2)

        stdin.close()
        release.write_text("release", encoding="utf-8")
        first = json.loads(await asyncio.wait_for(lines.get(), 10.0))
        second = json.loads(await asyncio.wait_for(lines.get(), 10.0))
        assert first["id"] == 101
        assert second["id"] == 102
        assert not first["result"]["isError"]
        assert not second["result"]["isError"]
        started = success(first, tools["start_logging"])
        status = success(second, tools["get_status"])
        assert started["state"] == "running"
        assert status["state"] == "running"
        assert status["session_id"] == started["session_id"]
        assert status["active_tasks"] is not None
        assert await asyncio.wait_for(process.wait(), 10.0) == 0
        assert await stderr.read() == b""
        await asyncio.wait_for(reader, 10.0)
        assert lines.empty()
        with SQLiteReader(archive) as reader_db:
            session = reader_db.read_session(started["session_id"])
        assert session.archive_status == "finalized"
        assert session.collector_state == SessionState.STOPPED
    finally:
        await _close_start_process(process, reader)


async def test_m26_1_stdio_start_is_serial_and_eof_waits_for_reply(
    tmp_path: Path,
) -> None:
    await _check_serial_start(tmp_path)


async def test_m26_1_release_failure_reaps_process_and_reader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before_tasks = _background_tasks()
    children: list[asyncio.subprocess.Process] = []
    spawn = asyncio.create_subprocess_exec
    write = Path.write_text

    async def track(*args: Any, **kwargs: Any) -> asyncio.subprocess.Process:
        process = await spawn(*args, **kwargs)
        children.append(process)
        return process

    def deny_release(path: Path, *args: Any, **kwargs: Any) -> int:
        if path == tmp_path / "release-start":
            raise PermissionError("release denied")
        return write(path, *args, **kwargs)

    try:
        with monkeypatch.context() as patch:
            patch.setattr(asyncio, "create_subprocess_exec", track)
            patch.setattr(Path, "write_text", deny_release)
            with pytest.raises(PermissionError, match="release denied"):
                await asyncio.wait_for(_check_serial_start(tmp_path), 30)
        assert len(children) == 1
        assert children[0].returncode is not None
        assert _background_tasks() <= before_tasks
    finally:
        for child in children:
            if child.returncode is None:
                child.kill()
                await asyncio.wait_for(child.wait(), 5)


@pytest.mark.parametrize(
    ("rights", "diagnostic_metadata", "case"),
    [
        ("control", True, "unavailable"),
        ("read,control", False, "no_field"),
        ("read,control", True, "storage"),
    ],
    ids=["control-unavailable", "read-control-no-flag", "read-control-flag"],
)
async def test_m26_2_status_failure_access_matrix(
    tmp_path: Path,
    rights: str,
    diagnostic_metadata: bool,
    case: str,
) -> None:
    blocked = tmp_path / "archive-is-directory"
    blocked.mkdir()
    args = [
        "--archive",
        str(blocked),
        "--simulator",
        "obd-can",
        "--allow",
        rights,
    ]
    if diagnostic_metadata:
        args.append("--diagnostic-metadata")
    async with peer(args) as client:
        await client.ready()
        tools = await client.tools()
        _validate_tool_schemas(tools)
        if case == "unavailable":
            assert "get_status" not in tools
        else:
            assert "get_status" in tools
            schema = tools["get_status"]["outputSchema"]
            properties = schema.get("properties", {})
            required = schema.get("required", [])
            assert ("failure_category" in properties) is diagnostic_metadata
            assert ("failure_category" in required) is diagnostic_metadata

        started = await client.call("start_logging", profile_id="local")
        assert started["result"]["isError"] is True
        assert "structuredContent" not in started["result"]
        assert started["result"]["content"][0]["text"] == "archive_unavailable"

        if case == "unavailable":
            hidden = await client.call("get_status")
            assert hidden["result"]["isError"] is True
            assert "structuredContent" not in hidden["result"]
            assert hidden["result"]["content"][0]["text"] == "forbidden"
        else:
            status = success(await client.call("get_status"), tools["get_status"])
            assert status["state"] == "failed"
            if case == "no_field":
                assert "failure_category" not in status
            else:
                assert case == "storage"
                assert status["failure_category"] == "storage"


async def test_m26_2_running_status_has_explicit_null_failure_category(
    tmp_path: Path,
) -> None:
    path = tmp_path / "normal.db"
    args = [
        "--archive",
        str(path),
        "--simulator",
        "obd-can",
        "--allow",
        "read,control",
        "--diagnostic-metadata",
    ]
    async with peer(args) as client:
        await client.ready()
        tools = await client.tools()
        _validate_tool_schemas(tools)
        schema = tools["get_status"]["outputSchema"]
        assert "failure_category" in schema.get("properties", {})
        assert "failure_category" in schema.get("required", [])
        started = success(
            await client.call("start_logging", profile_id="local"),
            tools["start_logging"],
        )
        status = await await_status(
            client,
            tools,
            "obd-can",
            "running",
            lambda value: value["state"] == "running",
        )
        assert status["session_id"] == started["session_id"]
        assert status["state"] == "running"
        assert "failure_category" in status
        assert status["failure_category"] is None
        stopped = success(
            await client.call("stop_logging", session_id=started["session_id"]),
            tools["stop_logging"],
        )
        assert stopped == {"state": "stopped", "archive_status": "finalized"}


async def _measured_call(
    client: Peer, ident: int, name: str, arguments: dict[str, Any]
) -> tuple[dict[str, Any], int, int]:
    request = _tool_frame(ident, name, arguments)
    client.process.stdin.write(request + b"\n")
    await client.process.stdin.drain()
    line = await asyncio.wait_for(client.process.stdout.readline(), 20.0)
    assert line, f"missing MCP response {ident}"
    reply = json.loads(line)
    assert reply["id"] == ident
    return reply, len(request), len(line.rstrip(b"\r\n"))


class CursorContractError(AssertionError):
    """The Replay cursor did not follow the fixed three-page contract."""


_CURSOR_STEPS: tuple[tuple[str, str | None, int], ...] = (
    ("0", "5", 5),
    ("5", "10", 5),
    ("10", None, 2),
)
_CURSOR_NEGATIVE_CASES: tuple[tuple[str, int, str | None, tuple[str, ...]], ...] = (
    ("repeat", 1, "5", ("0", "5")),
    ("early-null", 0, None, ("0",)),
    ("trailing-key", 2, "12", ("0", "5", "10")),
)


def _set_next_key(value: str | None) -> Callable[[dict[str, Any]], None]:
    def mutate(data: dict[str, Any]) -> None:
        data["next_key"] = value

    return mutate


def _mutate_page(
    index: int, mutate: Callable[[dict[str, Any]], None]
) -> Callable[[dict[str, Any]], None]:
    seen = 0

    def apply(data: dict[str, Any]) -> None:
        nonlocal seen
        if seen == index:
            mutate(data)
        seen += 1

    return apply


def _reply_page(
    reply: dict[str, Any],
    tool: dict[str, Any],
    *,
    next_key: str | None,
    items: int,
) -> dict[str, Any]:
    page = cast(dict[str, Any], success(reply, tool))
    if page["next_key"] != next_key:
        raise CursorContractError(
            f"next_key {page['next_key']!r} != expected {next_key!r}"
        )
    if len(page["items"]) != items:
        raise CursorContractError(
            f"page has {len(page['items'])} items, expected {items}"
        )
    if page["archive_status"] != "finalized":
        raise CursorContractError("archive is not finalized")
    return page


async def _measured_page(
    client: Peer,
    tools: dict[str, Any],
    *,
    ident: int,
    session_id: str,
    expected_from: str,
    expected_next: str | None,
    expected_items: int,
    mutate: Callable[[dict[str, Any]], None] | None = None,
) -> tuple[int, int, dict[str, Any]]:
    reply, request_size, response_size = await _measured_call(
        client,
        ident,
        "query_samples",
        {
            "session_id": session_id,
            "from_sequence": expected_from,
            "limit": 5,
            "parameter_id": "rpm",
        },
    )
    if mutate is not None:
        reply = rewrite_success_payload(reply, mutate)
    page = _reply_page(
        reply,
        tools["query_samples"],
        next_key=expected_next,
        items=expected_items,
    )
    return request_size, response_size, page


async def _walk_measured_pages(
    client: Peer,
    tools: dict[str, Any],
    session_id: str,
    *,
    sent_keys: list[str],
    mutate: Callable[[dict[str, Any]], None] | None = None,
) -> tuple[list[int], list[int], list[str | None], list[int]]:
    request_sizes: list[int] = []
    response_sizes: list[int] = []
    next_keys: list[str | None] = []
    page_items: list[int] = []
    key: str | None = "0"
    for position, (expected_from, expected_next, expected_items) in enumerate(
        _CURSOR_STEPS
    ):
        if key != expected_from:
            raise CursorContractError(f"cursor {key!r} != expected {expected_from!r}")
        if len(sent_keys) >= len(_CURSOR_STEPS):
            raise CursorContractError("page request bound exceeded")
        sent_keys.append(key)
        request_size, response_size, page = await _measured_page(
            client,
            tools,
            ident=102 + position,
            session_id=session_id,
            expected_from=key,
            expected_next=expected_next,
            expected_items=expected_items,
            mutate=mutate,
        )
        request_sizes.append(request_size)
        response_sizes.append(response_size)
        next_keys.append(page["next_key"])
        page_items.append(len(page["items"]))
        key = page["next_key"]
    if key is not None:
        raise CursorContractError(f"cursor did not end: {key!r}")
    return request_sizes, response_sizes, next_keys, page_items


def _context_archive(path: Path) -> None:
    with SQLiteStore(path) as store:
        store.start_session(
            SessionConfig(CONTEXT_SESSION, Protocol.OBD),
            profile(Protocol.OBD),
        )
        for sequence in range(12):
            store.append_poll(
                sample(sequence, session_id=CONTEXT_SESSION, value=sequence),
                revision=0,
            )
        store.finish_session(terminal(session_id=CONTEXT_SESSION))


async def test_m27_1_context_example_reports_actual_jsonrpc_frame_bytes(
    tmp_path: Path,
) -> None:
    path = tmp_path / "context-example.sqlite"
    _context_archive(path)
    request_sizes: list[int] = []
    response_sizes: list[int] = []
    sent_keys: list[str] = []

    async with peer(["--archive", str(path), "--session", CONTEXT_SESSION]) as client:
        await client.ready()
        tools = await client.tools()
        reply, request_size, response_size = await _measured_call(
            client, 101, "get_status", {}
        )
        request_sizes.append(request_size)
        response_sizes.append(response_size)
        status = success(reply, tools["get_status"])
        assert status == {
            "session_id": CONTEXT_SESSION,
            "protocol": "obd",
            "state": "stopped",
            "revision": "0",
            "pending": False,
            "committed_revision": "0",
            "committed_polls": "12",
            "archive_status": "finalized",
        }
        (
            page_request_sizes,
            page_response_sizes,
            next_keys,
            page_items,
        ) = await _walk_measured_pages(
            client,
            tools,
            status["session_id"],
            sent_keys=sent_keys,
        )
        request_sizes.extend(page_request_sizes)
        response_sizes.extend(page_response_sizes)

    assert sent_keys == ["0", "5", "10"]
    assert len(request_sizes) == 4
    assert next_keys == ["5", "10", None]
    assert page_items == [5, 5, 2]
    assert request_sizes == [94, 195, 195, 196]
    assert response_sizes == [526, 2782, 2784, 1260]
    assert sum(request_sizes) == 680
    assert sum(response_sizes) == 7352
    print(
        "M27 calls=4 "
        f"request_bytes={sum(request_sizes)} "
        f"response_bytes={sum(response_sizes)} "
        f"total={sum(request_sizes) + sum(response_sizes)}"
    )


@pytest.mark.parametrize(
    ("name", "bad_page", "bad_next", "expected_sent"),
    _CURSOR_NEGATIVE_CASES,
    ids=[item[0] for item in _CURSOR_NEGATIVE_CASES],
)
async def test_m27_1_rejects_bad_cursor_before_next_request(
    tmp_path: Path,
    name: str,
    bad_page: int,
    bad_next: str | None,
    expected_sent: tuple[str, ...],
) -> None:
    path = tmp_path / f"bad-cursor-{name}.sqlite"
    _context_archive(path)
    sent_keys: list[str] = []
    process: Any = None
    async with peer(["--archive", str(path), "--session", CONTEXT_SESSION]) as client:
        process = client.process
        await client.ready()
        tools = await client.tools()
        status = success(await client.call("get_status"), tools["get_status"])
        assert status["session_id"] == CONTEXT_SESSION
        with pytest.raises(CursorContractError, match="next_key"):
            async with asyncio.timeout(10.0):
                await _walk_measured_pages(
                    client,
                    tools,
                    status["session_id"],
                    sent_keys=sent_keys,
                    mutate=_mutate_page(bad_page, _set_next_key(bad_next)),
                )
    assert process is not None
    assert process.returncode == 0
    assert sent_keys == list(expected_sent)
    assert len(sent_keys) <= len(_CURSOR_STEPS)
