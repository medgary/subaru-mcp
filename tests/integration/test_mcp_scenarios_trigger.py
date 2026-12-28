"""M23. Validated trigger rules, recorded windows, archive and Replay."""

import asyncio
from itertools import pairwise

import pytest
from mcp_metadata_helpers import LocalPeer
from mcp_scenarios_helpers import (
    expected_value,
    service_for,
)
from mcp_visibility_helpers import (
    assert_events_match_archive,
    assert_samples_match_archive,
    rewrite_success_payload,
    wait_status,
)
from sprint06_oracle import check_cursor
from test_mcp_stdio import peer, success
from test_recording_service import until
from test_sprint_06_integration_final import walk

from subaru_mcp.storage.sqlite import SQLiteReader
from subaru_mcp.telemetry.capture import DiagnosticCapture, ThresholdRule
from subaru_mcp.telemetry.model import TelemetrySample

pytestmark = pytest.mark.asyncio

ALL = {
    "get_status",
    "get_capabilities",
    "query_samples",
    "get_events",
    "get_stats",
    "start_logging",
    "stop_logging",
    "configure_logging",
}
READ = {
    "get_status",
    "get_capabilities",
    "query_samples",
    "get_events",
    "get_stats",
}


def _expected_capture_events(
    polls,
    *,
    parameter_id: str,
    unit: str,
    threshold: int,
    before_count: int = 8,
    after_count: int = 8,
):
    """Independent reference for the accepted capture window semantics."""
    history = []
    armed = True
    active = None
    events = []

    def close(reason):
        nonlocal active
        events.append(
            {
                "trigger": active["trigger"],
                "before": tuple(active["before"]),
                "after": tuple(active["after"]),
                "requested_before": before_count,
                "requested_after": after_count,
                "close_reason": reason,
            }
        )
        active = None

    for poll in polls:
        record = poll.record
        crossing = None
        if (
            isinstance(record, TelemetrySample)
            and record.parameter_id == parameter_id
            and record.unit == unit
        ):
            was_armed = armed
            armed = record.value < threshold
            if was_armed and not armed:
                crossing = record
        if active is not None:
            active["after"].append(record)
            if len(active["after"]) == after_count:
                close("window_filled")
        elif crossing is not None:
            active = {
                "trigger": crossing,
                "before": history[-before_count:],
                "after": [],
            }
            if after_count == 0:
                close("window_filled")
        history.append(record)
    if active is not None:
        close("session_ended")
    return events


def _assert_archive_matches_expected_events(events, expected):
    assert len(events) == len(expected)
    for archived, reference in zip(events, expected, strict=True):
        assert archived.trigger == reference["trigger"]
        assert archived.before == reference["before"]
        assert archived.after == reference["after"]
        assert archived.requested_before == reference["requested_before"]
        assert archived.requested_after == reference["requested_after"]
        assert archived.close_reason == reference["close_reason"]


def _assert_polls_follow_scenario(polls, scenario: str, step: int):
    for poll in polls:
        record = poll.record
        assert isinstance(record, TelemetrySample)
        assert record.value == expected_value(
            scenario, step, record.sequence, record.parameter_id
        )


async def _full_window_route(
    path, mode: str, scenario: str, parameter_id: str, negative: bool
):
    threshold = 8
    args = [
        "--archive",
        str(path),
        "--simulator",
        mode,
        "--allow",
        "read,control,configure",
        "--diagnostic-metadata",
        "--scenario",
        scenario,
        "--scenario-step",
        "2",
        "--trigger",
        parameter_id,
        "count",
        str(threshold),
    ]
    async with peer(args) as client:
        await client.ready()
        tools = await client.tools()
        assert set(tools) == ALL
        pre_status = success(await client.call("get_status"), tools["get_status"])
        assert pre_status["state"] == "idle"
        assert pre_status["rule_status"] is None
        pre_caps = success(
            await client.call("get_capabilities"), tools["get_capabilities"]
        )
        assert pre_caps["discovered"] is False
        assert {p["status"] for p in pre_caps["parameters"]} == {"unknown"}
        assert {p["reason_code"] for p in pre_caps["parameters"]} == {"not_discovered"}

        started = success(
            await client.call("start_logging", profile_id="local"),
            tools["start_logging"],
        )
        sid = started["session_id"]
        running = await wait_status(
            client,
            tools,
            lambda s: (
                s["state"] == "running"
                and int(s["committed_polls"]) >= 50
                and s["rule_status"] == "ready"
            ),
        )
        assert running["failure_category"] is None
        tasks = running["active_tasks"]
        assert {task["parameter_id"] for task in tasks} == {
            f"roughness_{index}" for index in range(1, 5)
        }
        caps = success(await client.call("get_capabilities"), tools["get_capabilities"])
        assert caps["discovered"] is True
        assert [
            (p["parameter_id"], p["status"], p["reason_code"])
            for p in caps["parameters"]
        ] == [(f"roughness_{index}", "supported", "bit_set") for index in range(1, 5)]

        stopped = success(
            await client.call("stop_logging", session_id=sid),
            tools["stop_logging"],
        )
        assert stopped == {"state": "stopped", "archive_status": "finalized"}
        final = success(await client.call("get_status"), tools["get_status"])
        assert final["state"] == "stopped"
        assert final["rule_status"] == "ready"
        assert final["failure_category"] is None
        assert final["archive_status"] == "finalized"

        with SQLiteReader(path) as reader:
            session = reader.read_session(sid)
            revisions = list(reader.read_revisions(sid))
            polls = list(reader.read_polls(sid))
            events = list(reader.read_events(sid))
        assert session.archive_status == "finalized"
        assert len(polls) == int(final["committed_polls"])
        assert len(polls) >= 39
        assert [revision.revision for revision in revisions] == [0]
        _assert_polls_follow_scenario(polls, scenario, 2)
        expected_events = _expected_capture_events(
            polls,
            parameter_id=parameter_id,
            unit="count",
            threshold=threshold,
        )
        assert len(expected_events) == 1
        assert expected_events[0]["close_reason"] == "window_filled"
        assert len(expected_events[0]["after"]) == 8
        _assert_archive_matches_expected_events(events, expected_events)
        assert len(events) == 1
        event = events[0]
        assert (
            event.rule.parameter_id,
            event.rule.unit,
            event.rule.threshold,
        ) == (parameter_id, "count", threshold)
        trigger_sequence = event.trigger.sequence

        sample_pages, sample_keys = await walk(
            client,
            tools,
            "query_samples",
            "from_sequence",
            sid,
            7,
            len(polls) + 2,
        )
        check_cursor(sample_pages, sample_keys, "sequence")
        assert len(sample_pages) > 1
        samples = [item for page in sample_pages for item in page["items"]]
        assert_samples_match_archive(samples, polls)

        event_pages, event_keys = await walk(
            client,
            tools,
            "get_events",
            "from_trigger_sequence",
            sid,
            1,
            len(events) + 2,
        )
        check_cursor(event_pages, event_keys, "trigger_sequence")
        mcp_events = [item for page in event_pages for item in page["items"]]
        assert_events_match_archive(mcp_events, events, polls)
        assert [int(item["trigger_sequence"]) for item in mcp_events] == [
            trigger_sequence
        ]

        if negative:
            raw_samples = await client.call("query_samples", session_id=sid, limit=2)
            valid_samples = success(raw_samples, tools["query_samples"])
            assert len(valid_samples["items"]) == 2
            assert_samples_match_archive(valid_samples["items"], polls[:2])
            typed = valid_samples["items"][0]["value"]
            assert typed is not None
            original = (
                int(typed["value"]) if typed["type"] == "integer" else typed["value"]
            )
            assert isinstance(original, int | float)
            replacement = (
                str(original + 1)
                if typed["type"] == "integer"
                else float(original) + 1.0
            )

            def mutate_value(data):
                data["items"][0]["value"] = {
                    "type": typed["type"],
                    "value": replacement,
                }

            changed = success(
                rewrite_success_payload(raw_samples, mutate_value),
                tools["query_samples"],
            )
            assert changed["items"] != valid_samples["items"]
            with pytest.raises(AssertionError):
                assert_samples_match_archive(changed["items"], polls[:2])

            changed = success(
                rewrite_success_payload(raw_samples, lambda data: data["items"].pop(0)),
                tools["query_samples"],
            )
            assert len(changed["items"]) == 1
            with pytest.raises(AssertionError, match="sample count differs"):
                assert_samples_match_archive(changed["items"], polls[:2])

            raw_events = await client.call("get_events", session_id=sid, limit=1)
            valid_event = success(raw_events, tools["get_events"])
            assert len(valid_event["items"]) == 1
            assert_events_match_archive(valid_event["items"], events[:1], polls)
            shifted = str(trigger_sequence + 1)
            changed = success(
                rewrite_success_payload(
                    raw_events,
                    lambda data: data["items"][0].__setitem__(
                        "trigger_sequence", shifted
                    ),
                ),
                tools["get_events"],
            )
            with pytest.raises(AssertionError):
                assert_events_match_archive(changed["items"], events[:1], polls)
            changed = success(
                rewrite_success_payload(raw_events, lambda data: data["items"].pop(0)),
                tools["get_events"],
            )
            with pytest.raises(AssertionError, match="event count differs"):
                assert_events_match_archive(changed["items"], events[:1], polls)
        else:
            raw_events = await client.call("get_events", session_id=sid, limit=1)
            valid_event = success(raw_events, tools["get_events"])
            assert len(valid_event["items"]) == 1
            assert_events_match_archive(valid_event["items"], events[:1], polls)

    async with peer(["--archive", str(path), "--session", sid]) as replay:
        await replay.ready()
        replay_tools = await replay.tools()
        assert set(replay_tools) == READ
        status = success(await replay.call("get_status"), replay_tools["get_status"])
        assert status["session_id"] == sid
        assert "rule_status" not in status
        assert "failure_category" not in status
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
            1,
            len(events) + 2,
        )
        check_cursor(event_pages, event_keys, "trigger_sequence")
        replay_events = [item for page in event_pages for item in page["items"]]
        assert_events_match_archive(replay_events, events, polls)
        assert (
            replay_events[0]["trigger_sequence"],
            replay_events[0]["close_reason"],
        ) == (
            str(trigger_sequence),
            "window_filled",
        )


@pytest.mark.parametrize(
    "mode,scenario,parameter_id,negative",
    [
        ("ssm-can", "multiple_cylinder_misfire", "roughness_1", True),
        ("ssm-kline", "p0304_hot_load", "roughness_4", False),
    ],
)
async def test_m23_2_m23_3_full_window_archive_replay_and_tamper_detection(
    tmp_path, mode, scenario, parameter_id, negative
):
    await _full_window_route(
        tmp_path / f"{mode}-{parameter_id}.db",
        mode,
        scenario,
        parameter_id,
        negative,
    )


async def test_m23_2_partial_window_on_stop_is_session_ended(tmp_path, monkeypatch):
    path = tmp_path / "partial-window.db"
    rule = ThresholdRule("roughness_1", "count", 8)
    original = DiagnosticCapture.on_record
    state = {"triggered": False, "gated": False}
    entered, release = asyncio.Event(), asyncio.Event()

    async def observe(capture, record):
        if state["triggered"] and not state["gated"]:
            state["gated"] = True
            entered.set()
            await asyncio.wait_for(release.wait(), 10)
        had_window = capture._window is not None
        await original(capture, record)
        if not had_window and capture._window is not None:
            state["triggered"] = True

    async with service_for(
        path,
        "ssm-can",
        scenario="multiple_cylinder_misfire",
        step=2,
        rule=rule,
    ) as svc:
        with monkeypatch.context() as patch:
            patch.setattr(DiagnosticCapture, "on_record", observe)
            sid = await svc.start_logging("local")
            await asyncio.wait_for(entered.wait(), 10)
            stop = asyncio.create_task(svc.stop_logging(sid))
            try:
                await until(svc, lambda s: s.state == "stopping")
            finally:
                release.set()
            assert await asyncio.wait_for(stop, 10) == "stopped"
        final = await svc.get_status()
        assert final.archive_status == "finalized"
        with SQLiteReader(path) as reader:
            polls = list(reader.read_polls(sid))
            events = list(reader.read_events(sid))
    expected = _expected_capture_events(
        polls, parameter_id="roughness_1", unit="count", threshold=8
    )
    assert len(events) == 1
    assert events[0].close_reason == "session_ended"
    assert len(events[0].after) < 8
    assert len(expected) == 1
    assert expected[0]["close_reason"] == "session_ended"
    _assert_archive_matches_expected_events(events, expected)
    assert events[0].trigger.value >= 8


@pytest.mark.parametrize(
    "name,mode,scenario,step,rule,expected_status",
    [
        ("disabled", "ssm-can", "healthy", 1, None, "disabled"),
        (
            "ready-no-crossing",
            "ssm-can",
            "healthy",
            1,
            ThresholdRule("roughness_4", "count", 255),
            "ready",
        ),
        (
            "unavailable",
            "ssm-can",
            "unsupported_parameter",
            1,
            ThresholdRule("roughness_4", "count", 8),
            "unavailable",
        ),
    ],
)
async def test_m23_4_empty_reasons_are_distinct(
    tmp_path, name, mode, scenario, step, rule, expected_status
):
    path = tmp_path / f"{name}.db"
    async with service_for(path, mode, scenario=scenario, step=step, rule=rule) as svc:
        client = LocalPeer(svc, extended=True)
        await client.ready()
        tools = await client.tools()
        sid = await svc.start_logging("local")
        await until(svc, lambda s: s.committed_polls >= 12)
        running = success(await client.call("get_status"), tools["get_status"])
        assert running["state"] == "running"
        assert running["rule_status"] == expected_status
        await svc.stop_logging(sid)
        final = success(await client.call("get_status"), tools["get_status"])
        assert final["rule_status"] == expected_status
        assert final["archive_status"] == "finalized"
        page = success(
            await client.call("get_events", session_id=sid, limit=50),
            tools["get_events"],
        )
        assert page == {
            "archive_status": "finalized",
            "next_key": None,
            "items": [],
        }


async def test_m23_4_zero_threshold_triggers_on_valid_zero(tmp_path):
    path = tmp_path / "zero-threshold.db"
    rule = ThresholdRule("roughness_1", "count", 0)
    async with service_for(
        path, "ssm-can", scenario="healthy", step=1, rule=rule
    ) as svc:
        sid = await svc.start_logging("local")
        await until(svc, lambda s: s.committed_polls >= 14)
        await svc.stop_logging(sid)
        with SQLiteReader(path) as reader:
            polls = list(reader.read_polls(sid))
            events = list(reader.read_events(sid))
    expected = _expected_capture_events(
        polls, parameter_id="roughness_1", unit="count", threshold=0
    )
    assert len(events) == len(expected) == 1
    assert events[0].rule.threshold == 0
    assert events[0].trigger.parameter_id == "roughness_1"
    assert events[0].trigger.unit == "count"
    assert events[0].trigger.value == 0
    assert events[0].close_reason == "window_filled"
    _assert_archive_matches_expected_events(events, expected)


async def test_m23_4_rearm_after_below_threshold_produces_later_window(tmp_path):
    path = tmp_path / "rearm.db"
    rule = ThresholdRule("roughness_4", "count", 2)
    async with service_for(
        path,
        "ssm-can",
        scenario="intermittent_misfire",
        step=2,
        rule=rule,
    ) as svc:
        sid = await svc.start_logging("local")
        await until(svc, lambda s: s.committed_polls >= 55)
        await svc.stop_logging(sid)
        with SQLiteReader(path) as reader:
            polls = list(reader.read_polls(sid))
            events = list(reader.read_events(sid))
    expected = _expected_capture_events(
        polls, parameter_id="roughness_4", unit="count", threshold=2
    )
    assert len(events) == len(expected)
    assert len(events) >= 2
    _assert_archive_matches_expected_events(events, expected)
    for first, second in pairwise(events):
        between = [
            poll.record
            for poll in polls
            if isinstance(poll.record, TelemetrySample)
            and poll.record.parameter_id == "roughness_4"
            and first.trigger.sequence < poll.record.sequence < second.trigger.sequence
        ]
        assert any(record.value < 2 for record in between)
    _assert_polls_follow_scenario(polls, "intermittent_misfire", 2)
