"""M24. Unsupported capability, valid zeros, cylinder profiles, and reset."""

import asyncio

import pytest
from mcp_metadata_helpers import LocalPeer
from mcp_scenarios_helpers import (
    SSM_MODES,
    expected_ssm_state,
    expected_value,
    phase_index,
    service_for,
    ssm_read_addresses,
)
from mcp_visibility_helpers import error_text, wait_status
from test_mcp_stdio import success
from test_recording_service import until

from subaru_mcp.simulator.server import SimulatorServer
from subaru_mcp.storage.sqlite import SQLiteReader
from subaru_mcp.telemetry.capture import ThresholdRule
from subaru_mcp.telemetry.model import TelemetrySample

pytestmark = pytest.mark.asyncio


async def _wait_for_polls(svc, sid, minimum, *, foreign_sid=None):
    async with asyncio.timeout(10):
        while True:
            status = await svc.get_status()
            if status.session_id == sid and status.state in ("failed", "stopped"):
                error = svc._run.error if svc._run is not None else None
                raise AssertionError(
                    f"session {sid} became {status.state} before {minimum} polls; "
                    f"error={error!r}; foreign_session_id={foreign_sid!r}"
                )
            if (
                status.session_id == sid
                and status.state == "running"
                and status.committed_polls >= minimum
            ):
                return status
            await asyncio.sleep(0.005)


@pytest.mark.parametrize("mode", SSM_MODES)
async def test_m24_1_unsupported_parameter_is_missing_and_cannot_be_enabled(
    tmp_path, monkeypatch, mode
):
    path = tmp_path / f"unsupported-{mode}.db"
    servers = []
    original_start = SimulatorServer.start

    async def observe(server):
        servers.append(server)
        await original_start(server)

    monkeypatch.setattr(SimulatorServer, "start", observe)
    rule = ThresholdRule("roughness_4", "count", 8)
    async with service_for(
        path,
        mode,
        scenario="unsupported_parameter",
        step=1,
        rule=rule,
    ) as svc:
        client = LocalPeer(svc, extended=True)
        await client.ready()
        tools = await client.tools()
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
                and int(s["committed_polls"]) >= 8
                and s["rule_status"] == "unavailable"
            ),
        )
        assert running["failure_category"] is None
        assert {task["parameter_id"] for task in running["active_tasks"]} == {
            "roughness_1",
            "roughness_2",
            "roughness_3",
        }
        caps = success(await client.call("get_capabilities"), tools["get_capabilities"])
        assert caps["discovered"] is True
        assert [
            (p["parameter_id"], p["status"], p["reason_code"])
            for p in caps["parameters"]
        ] == [
            ("roughness_1", "supported", "bit_set"),
            ("roughness_2", "supported", "bit_set"),
            ("roughness_3", "supported", "bit_set"),
            ("roughness_4", "unsupported", "bit_clear"),
        ]
        assert len(servers) == 1
        code = "6" if mode == "ssm-can" else "3"
        before_commands = len(servers[0].commands)
        rejected = await client.call(
            "configure_logging",
            session_id=sid,
            expected_revision="0",
            overrides=[{"parameter_id": "roughness_4", "enabled": True}],
        )
        assert error_text(rejected) == "invalid_profile"
        after_reject = success(await client.call("get_status"), tools["get_status"])
        assert after_reject["revision"] == "0"
        assert after_reject["pending"] is False
        assert {task["parameter_id"] for task in after_reject["active_tasks"]} == {
            "roughness_1",
            "roughness_2",
            "roughness_3",
        }
        assert len(servers[0].commands) == before_commands
        await svc.stop_logging(sid)
        commands = tuple(servers[0].commands)
        addresses = ssm_read_addresses(commands, code)
        assert set(addresses) == {0xCE, 0xCF, 0xD8}
        assert 0xD9 not in addresses
        for address in (0xCE, 0xCF, 0xD8):
            assert addresses.count(address) > 0

    with SQLiteReader(path) as reader:
        session = reader.read_session(sid)
        revisions = list(reader.read_revisions(sid))
        polls = list(reader.read_polls(sid))
    assert session.archive_status == "finalized"
    assert [revision.revision for revision in revisions] == [0]
    assert {task.parameter_id for task in revisions[0].tasks} == {
        "roughness_1",
        "roughness_2",
        "roughness_3",
    }
    assert polls
    assert {poll.record.parameter_id for poll in polls} == {
        "roughness_1",
        "roughness_2",
        "roughness_3",
    }
    for poll in polls:
        record = poll.record
        assert isinstance(record, TelemetrySample)
        assert record.unit == "count" and record.value == 0
        assert poll.quality.value == "good"


@pytest.mark.parametrize("mode", SSM_MODES)
async def test_m24_2_healthy_all_supported_valid_zero_measurements_do_not_trigger(
    tmp_path, mode
):
    path = tmp_path / f"healthy-zero-{mode}.db"
    rule = ThresholdRule("roughness_4", "count", 1)
    async with service_for(path, mode, scenario="healthy", step=1, rule=rule) as svc:
        client = LocalPeer(svc, extended=True)
        await client.ready()
        tools = await client.tools()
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
                and int(s["committed_polls"]) >= 16
                and s["rule_status"] == "ready"
            ),
        )
        caps = success(await client.call("get_capabilities"), tools["get_capabilities"])
        assert [
            (p["parameter_id"], p["status"], p["reason_code"])
            for p in caps["parameters"]
        ] == [(f"roughness_{index}", "supported", "bit_set") for index in range(1, 5)]
        await svc.stop_logging(sid)
        page = success(
            await client.call("get_events", session_id=sid, limit=50),
            tools["get_events"],
        )
        assert page == {
            "archive_status": "finalized",
            "next_key": None,
            "items": [],
        }
        assert running["failure_category"] is None

    with SQLiteReader(path) as reader:
        polls = list(reader.read_polls(sid))
        events = list(reader.read_events(sid))
    assert events == []
    good = [
        poll
        for poll in polls
        if poll.quality.value == "good"
        and isinstance(poll.record, TelemetrySample)
        and poll.record.value == 0
        and poll.record.unit == "count"
    ]
    assert {poll.record.parameter_id for poll in good} == {
        f"roughness_{index}" for index in range(1, 5)
    }


@pytest.mark.parametrize("mode", SSM_MODES)
@pytest.mark.parametrize(
    "scenario",
    ["p0304_hot_load", "multiple_cylinder_misfire", "intermittent_misfire"],
)
async def test_m24_3_profiles_distinguish_cylinders_and_return_to_zero(
    tmp_path, mode, scenario
):
    path = tmp_path / f"{mode}-{scenario}.db"
    async with service_for(path, mode, scenario=scenario, step=1) as svc:
        sid = await svc.start_logging("local")
        await until(svc, lambda s: s.committed_polls >= 86)
        await svc.stop_logging(sid)
        with SQLiteReader(path) as reader:
            polls = list(reader.read_polls(sid))
        assert polls
    observed = {f"roughness_{index}": {} for index in range(1, 5)}
    for poll in polls:
        record = poll.record
        assert isinstance(record, TelemetrySample)
        index = phase_index(record.sequence, 1)
        expected = expected_value(scenario, 1, record.sequence, record.parameter_id)
        assert record.value == expected
        observed[record.parameter_id][index] = record.value
    for parameter_id, phases in observed.items():
        assert 6 in phases, (scenario, parameter_id)
    expected_sixty = expected_ssm_state(scenario, 6)
    assert (
        tuple(observed[f"roughness_{index}"][6] for index in range(1, 5))
        == expected_sixty
    )
    if scenario == "p0304_hot_load":
        assert expected_sixty == (0, 0, 0, 8)
        assert observed["roughness_4"][5] == 2
        assert observed["roughness_4"][6] == 8
        assert observed["roughness_4"][8] == 21
    elif scenario == "multiple_cylinder_misfire":
        assert expected_sixty == (8, 0, 0, 8)
        assert observed["roughness_1"][6] == 8
        assert observed["roughness_2"][6] == 0
        assert observed["roughness_3"][6] == 0
        assert observed["roughness_4"][6] == 8
    else:
        assert expected_sixty == (0, 0, 0, 0)
        assert observed["roughness_4"][5] == 4
        assert observed["roughness_4"][6] == 0
        assert observed["roughness_4"][2] == 2


async def test_m24_4_restart_after_event_does_not_carry_window_or_history(tmp_path):
    path = tmp_path / "restart-after-event.db"
    rule = ThresholdRule("roughness_1", "count", 8)
    async with service_for(
        path,
        "ssm-can",
        scenario="multiple_cylinder_misfire",
        step=2,
        rule=rule,
    ) as svc:
        first = await svc.start_logging("local")
        await until(svc, lambda s: s.committed_polls >= 50)
        await svc.stop_logging(first)
        first_status = await svc.get_status()
        assert first_status.state == "stopped"
        assert first_status.archive_status == "finalized"
        with SQLiteReader(path) as reader:
            first_polls = list(reader.read_polls(first))
            first_events = list(reader.read_events(first))
        assert first_polls and first_events
        assert first_events[0].close_reason == "window_filled"

        second = await svc.start_logging("local")
        assert second != first
        await until(
            svc,
            lambda s: (
                s.session_id == second
                and s.state == "running"
                and s.committed_polls >= 3
            ),
        )
        fresh = await svc.get_status()
        assert fresh.revision == 0
        assert fresh.committed_revision == 0
        assert fresh.rule_status == "ready"
        assert fresh.failure_category is None
        await svc.stop_logging(second)
        with SQLiteReader(path) as reader:
            second_polls = list(reader.read_polls(second))
            second_events = list(reader.read_events(second))
        assert second_polls
        assert second_polls[0].record.sequence == 0
        assert [poll.record.sequence for poll in second_polls] == list(
            range(len(second_polls))
        )
        assert second_events == []
        for poll in second_polls:
            record = poll.record
            assert isinstance(record, TelemetrySample)
            assert record.value == expected_value(
                "multiple_cylinder_misfire",
                2,
                record.sequence,
                record.parameter_id,
            )


async def test_m24_4_restart_resets_zero_threshold_armed_and_history(tmp_path):
    path = tmp_path / "restart-zero-armed.db"
    rule = ThresholdRule("roughness_1", "count", 0)
    async with service_for(
        path, "ssm-can", scenario="healthy", step=2, rule=rule
    ) as svc:
        first = await svc.start_logging("local")
        await _wait_for_polls(svc, first, 24)
        await svc.stop_logging(first)
        first_status = await svc.get_status()
        assert first_status.session_id == first
        assert first_status.state == "stopped"
        assert first_status.archive_status == "finalized"

        second = await svc.start_logging("local")
        assert second != first
        await _wait_for_polls(svc, second, 24, foreign_sid=first)
        await svc.stop_logging(second)
        second_status = await svc.get_status()
        assert second_status.session_id == second
        assert second_status.state == "stopped"
        assert second_status.archive_status == "finalized"

    with SQLiteReader(path) as reader:
        for sid in (first, second):
            session = reader.read_session(sid)
            revisions = list(reader.read_revisions(sid))
            polls = list(reader.read_polls(sid))
            events = list(reader.read_events(sid))
            assert session.archive_status == "finalized"
            assert [revision.revision for revision in revisions] == [0]
            assert len(polls) >= 24
            assert polls[0].record.sequence == 0
            assert polls[0].revision == 0
            assert [poll.record.sequence for poll in polls] == list(range(len(polls)))
            assert all(poll.record.session_id == sid for poll in polls)

            matches = [
                (index, poll)
                for index, poll in enumerate(polls)
                if isinstance(poll.record, TelemetrySample)
                and poll.quality.value == "good"
                and poll.record.session_id == sid
                and poll.record.parameter_id == "roughness_1"
                and poll.record.unit == "count"
                and poll.record.value == 0
            ]
            assert matches
            trigger_index, trigger_poll = matches[0]
            assert trigger_index < 8
            assert len(events) == 1, (
                f"session {sid}: expected one event from the first suitable "
                f"zero measurement, got {len(events)} events"
            )
            event = events[0]
            assert (
                event.rule.parameter_id,
                event.rule.unit,
                event.rule.threshold,
            ) == ("roughness_1", "count", 0)
            assert event.trigger == trigger_poll.record
            assert event.before == tuple(poll.record for poll in polls[:trigger_index])
            assert event.after == tuple(
                poll.record for poll in polls[trigger_index + 1 : trigger_index + 9]
            )
            assert len(event.after) == 8
            assert event.requested_before == 8
            assert event.requested_after == 8
            assert event.close_reason == "window_filled"
            assert all(
                record.session_id == sid
                for record in (event.trigger, *event.before, *event.after)
            )
            assert any(
                isinstance(poll.record, TelemetrySample)
                and poll.record.session_id == sid
                and poll.record.parameter_id == "roughness_1"
                and poll.record.value == 0
                for poll in polls[trigger_index + 9 :]
            )
