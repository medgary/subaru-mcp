"""M21. Local scenario selection, strict launch errors, and permissions."""

from dataclasses import replace
from datetime import UTC, datetime

import pytest
from mcp_metadata_helpers import LocalPeer
from mcp_scenarios_helpers import (
    BASELINE_EXTENDED_DIGEST,
    BASELINE_NORMAL_DIGEST,
    MODES,
    SCENARIOS,
    discovered,
    expected_value,
    make_profile,
    run_rejected,
    service_for,
    tools_digest,
)
from mcp_visibility_helpers import error_text, wait_status
from test_mcp_stdio import peer, success

from subaru_mcp.telemetry.clock import ManualClock

pytestmark = pytest.mark.asyncio

READ = {"get_status", "get_capabilities", "query_samples", "get_events", "get_stats"}
ALL = READ | {"start_logging", "stop_logging", "configure_logging"}


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("extended", [False, True])
async def test_m21_1_no_new_flags_preserve_head_tools_and_idle(
    tmp_path, mode, extended
):
    path = tmp_path / f"{mode}-{extended}.db"
    args = [
        "--archive",
        str(path),
        "--simulator",
        mode,
        "--allow",
        "read,control,configure",
    ]
    if extended:
        args.append("--diagnostic-metadata")
    async with peer(args) as client:
        await client.ready()
        tools = await client.tools()
        assert set(tools) == ALL
        assert "raw" not in tools
        expected = BASELINE_EXTENDED_DIGEST if extended else BASELINE_NORMAL_DIGEST
        assert tools_digest(tools) == expected
        idle = success(await client.call("get_status"), tools["get_status"])
        assert idle["state"] == "idle"
        assert idle["session_id"] is None
        if extended:
            assert idle["rule_status"] is None
            assert idle["failure_category"] is None
    assert not path.exists()


@pytest.mark.parametrize("mode", MODES)
async def test_m21_1_default_and_explicit_healthy_zero_are_identical(tmp_path, mode):
    from subaru_mcp.mcp.__main__ import simulator

    default = simulator(mode)
    explicit = make_profile(mode, scenario="healthy", step=0)
    assert replace(default, registry=explicit.registry) == explicit
    assert default.rule is None

    clock = ManualClock(utc_start=datetime(2026, 1, 1, tzinfo=UTC))
    async with discovered(default, clock) as (_, default_executor, default_catalog):
        tasks = default.schedule(default_catalog, clock.monotonic_ns())
        baseline_values = {}
        for task in tasks:
            outcome = await default_executor.execute_record(task, sequence=0)
            assert outcome.error is None
            baseline_values[task.parameter.definition.id] = outcome.record.value
    async with discovered(explicit, clock) as (_, explicit_executor, explicit_catalog):
        tasks = explicit.schedule(explicit_catalog, clock.monotonic_ns())
        explicit_values = {}
        for task in tasks:
            outcome = await explicit_executor.execute_record(task, sequence=0)
            assert outcome.error is None
            explicit_values[task.parameter.definition.id] = outcome.record.value
    assert explicit_values == baseline_values
    for parameter_id, value in baseline_values.items():
        assert value == expected_value("healthy", 0, 0, parameter_id)


@pytest.mark.parametrize(
    "mode,scenario",
    [("obd-can", "healthy")]
    + [("ssm-can", scenario) for scenario in SCENARIOS]
    + [("ssm-kline", scenario) for scenario in SCENARIOS],
)
async def test_m21_2_every_allowed_pair_starts_through_real_stdio(
    tmp_path, mode, scenario
):
    path = tmp_path / f"{mode}-{scenario}.db"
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
    ]
    async with peer(args) as client:
        await client.ready()
        tools = await client.tools()
        assert set(tools) == ALL
        assert "raw" not in tools
        idle = success(await client.call("get_status"), tools["get_status"])
        assert idle["state"] == "idle"
        assert idle["rule_status"] is None
        started = success(
            await client.call("start_logging", profile_id="local"),
            tools["start_logging"],
        )
        sid = started["session_id"]
        running = await wait_status(
            client,
            tools,
            lambda s: s["state"] == "running" and int(s["committed_polls"]) >= 1,
        )
        assert running["rule_status"] == "disabled"
        assert running["failure_category"] is None
        task_ids = {task["parameter_id"] for task in running["active_tasks"]}
        expected_ids = (
            {"rpm", "load", "coolant"}
            if mode == "obd-can"
            else (
                {"roughness_1", "roughness_2", "roughness_3"}
                if scenario == "unsupported_parameter"
                else {f"roughness_{i}" for i in range(1, 5)}
            )
        )
        assert task_ids == expected_ids
        stopped = success(
            await client.call("stop_logging", session_id=sid),
            tools["stop_logging"],
        )
        assert stopped["state"] == "stopped"
        assert stopped["archive_status"] == "finalized"


async def _assert_rejected(tmp_path, name, args):
    path = tmp_path / f"{name}.db"
    code, stdout, stderr = await run_rejected(["--archive", str(path), *args])
    assert code == 2
    assert stdout == b""
    assert stderr.replace(b"\r\n", b"\n") == b"Invalid local configuration.\n"
    assert not path.exists()
    return stdout, stderr


@pytest.mark.parametrize(
    "name,args",
    [
        ("unknown-scenario", ["--simulator", "ssm-can", "--scenario", "unknown"]),
        (
            "private-scenario",
            ["--simulator", "ssm-can", "--scenario", "PRIVATE_MARKER"],
        ),
        ("empty-scenario", ["--simulator", "ssm-can", "--scenario", ""]),
        ("case-scenario", ["--simulator", "ssm-can", "--scenario", "Healthy"]),
        (
            "obd-hot",
            ["--simulator", "obd-can", "--scenario", "p0304_hot_load"],
        ),
        (
            "obd-intermittent",
            ["--simulator", "obd-can", "--scenario", "intermittent_misfire"],
        ),
        (
            "obd-multiple",
            [
                "--simulator",
                "obd-can",
                "--scenario",
                "multiple_cylinder_misfire",
            ],
        ),
        (
            "obd-unsupported",
            ["--simulator", "obd-can", "--scenario", "unsupported_parameter"],
        ),
        ("step-without-scenario", ["--simulator", "ssm-can", "--scenario-step", "1"]),
        (
            "zero-step-without-scenario",
            ["--simulator", "ssm-can", "--scenario-step", "0"],
        ),
        (
            "repeat-scenario",
            [
                "--simulator",
                "ssm-can",
                "--scenario",
                "healthy",
                "--scenario",
                "healthy",
            ],
        ),
        (
            "repeat-scenario-equals",
            ["--simulator", "ssm-can", "--scenario=healthy", "--scenario", "healthy"],
        ),
        (
            "repeat-step",
            [
                "--simulator",
                "ssm-can",
                "--scenario",
                "healthy",
                "--scenario-step",
                "1",
                "--scenario-step",
                "1",
            ],
        ),
        (
            "repeat-trigger",
            [
                "--simulator",
                "ssm-can",
                "--trigger",
                "roughness_1",
                "count",
                "8",
                "--trigger",
                "roughness_1",
                "count",
                "8",
            ],
        ),
        (
            "replay-default-scenario",
            ["--session", "missing", "--scenario", "healthy"],
        ),
        (
            "replay-default-step",
            ["--session", "missing", "--scenario-step", "0"],
        ),
        (
            "replay-default-trigger",
            ["--session", "missing", "--trigger", "rpm", "rpm", "0"],
        ),
        (
            "replay-explicit-defaults",
            [
                "--session",
                "missing",
                "--scenario",
                "healthy",
                "--scenario-step",
                "0",
            ],
        ),
        (
            "replay-equals",
            ["--session", "missing", "--scenario=healthy"],
        ),
        (
            "equals-invalid-trigger",
            [
                "--simulator",
                "ssm-can",
                "--scenario=healthy",
                "--trigger=roughness_1",
                "count",
                "256",
            ],
        ),
    ],
)
async def test_m21_3_invalid_names_pairs_duplicates_and_replay_are_rejected(
    tmp_path, name, args
):
    await _assert_rejected(tmp_path, name, args)


@pytest.mark.parametrize(
    "value",
    ["-1", "11", "1.5", "NaN", "infinity", "", "01", "1_0", "true"],
)
async def test_m21_3_invalid_steps_are_rejected(tmp_path, value):
    await _assert_rejected(
        tmp_path,
        f"step-{value or 'empty'}",
        [
            "--simulator",
            "ssm-can",
            "--scenario",
            "healthy",
            "--scenario-step",
            value,
        ],
    )


@pytest.mark.parametrize(
    "name,values",
    [
        ("missing-two", ["roughness_1", "count"]),
        ("too-many", ["roughness_1", "count", "8", "extra"]),
        ("unknown-id", ["roughness_5", "count", "8"]),
        ("private-id", ["PRIVATE_MARKER", "count", "8"]),
        ("empty-id", ["", "count", "8"]),
        ("wrong-unit", ["roughness_1", "rpm", "8"]),
        ("empty-unit", ["roughness_1", "", "8"]),
        ("fraction", ["roughness_1", "count", "8.0"]),
        ("exponent", ["roughness_1", "count", "8e0"]),
        ("nan", ["roughness_1", "count", "NaN"]),
        ("infinity", ["roughness_1", "count", "infinity"]),
        ("suffix", ["roughness_1", "count", "8x"]),
        ("plus", ["roughness_1", "count", "+8"]),
        ("leading-zero", ["roughness_1", "count", "08"]),
        ("space-prefix", ["roughness_1", "count", " 8"]),
        ("space-suffix", ["roughness_1", "count", "8 "]),
        ("empty-threshold", ["roughness_1", "count", ""]),
        ("negative", ["roughness_1", "count", "-1"]),
        ("too-high", ["roughness_1", "count", "256"]),
        ("obd-id-on-ssm", ["rpm", "rpm", "10"]),
    ],
)
async def test_m21_3_invalid_trigger_forms_are_rejected(tmp_path, name, values):
    await _assert_rejected(
        tmp_path,
        f"trigger-{name}",
        ["--simulator", "ssm-can", "--trigger", *values],
    )


@pytest.mark.parametrize(
    "arguments",
    [
        ["--simulator", "obd-can", "--trigger", "roughness_1", "count", "8"],
        ["--simulator", "obd-can", "--trigger", "rpm", "rpm", "-1"],
        ["--simulator", "obd-can", "--trigger", "rpm", "rpm", "16384"],
        ["--simulator", "obd-can", "--trigger", "coolant", "C", "-41"],
        ["--simulator", "obd-can", "--trigger", "coolant", "C", "216"],
        ["--simulator", "obd-can", "--trigger", "load", "%", "-1"],
        ["--simulator", "obd-can", "--trigger", "load", "%", "101"],
        ["--simulator", "ssm-can", "--trigger", "roughness_4", "rpm", "8"],
    ],
)
async def test_m21_3_out_of_range_and_wrong_protocol_rules_are_rejected(
    tmp_path, arguments
):
    name = "-".join(arguments).replace(" ", "_").replace("/", "_")
    await _assert_rejected(tmp_path, name[:80], arguments)


async def test_m21_3_help_is_preserved():
    code, stdout, stderr = await run_rejected(["--help"])
    assert code == 0
    assert stderr == b""
    text = stdout.decode("utf-8").lower()
    assert "usage:" in text
    assert "--scenario" in text
    assert "--scenario-step" in text
    assert "--trigger" in text


async def test_m21_3_equals_forms_are_accepted_with_same_constraints(tmp_path):
    path = tmp_path / "equals.db"
    args = [
        "--archive",
        str(path),
        "--simulator",
        "ssm-can",
        "--allow",
        "read,control,configure",
        "--diagnostic-metadata",
        "--scenario=healthy",
        "--scenario-step=0",
        "--trigger=roughness_1",
        "count",
        "8",
    ]
    async with peer(args) as client:
        await client.ready()
        tools = await client.tools()
        started = success(
            await client.call("start_logging", profile_id="local"),
            tools["start_logging"],
        )
        running = await wait_status(
            client,
            tools,
            lambda s: (
                s["state"] == "running"
                and int(s["committed_polls"]) >= 1
                and s["rule_status"] == "ready"
            ),
        )
        assert running["failure_category"] is None
        stopped = success(
            await client.call("stop_logging", session_id=started["session_id"]),
            tools["stop_logging"],
        )
        assert stopped["state"] == "stopped"


@pytest.mark.parametrize(
    "field,value",
    [
        ("scenario", "PRIVATE_MARKER"),
        ("scenario_step", 2),
        ("trigger", {"parameter_id": "PRIVATE_MARKER"}),
    ],
)
async def test_m21_4_injected_new_fields_are_rejected_without_state_change(
    tmp_path, field, value
):
    path = tmp_path / "injection.db"
    async with service_for(path, "obd-can") as svc:
        client = LocalPeer(svc, extended=True)
        await client.ready()
        tools = await client.tools()
        reply = await client.call("get_status", **{field: value})
        assert "PRIVATE_MARKER" not in str(reply)
        assert "error" in reply or reply["result"]["isError"]
        idle = success(await client.call("get_status"), tools["get_status"])
        assert idle["state"] == "idle"
        assert idle["session_id"] is None
        assert idle["rule_status"] is None
        assert not path.exists()


async def test_m21_4_read_only_does_not_gain_control(tmp_path):
    path = tmp_path / "read-only.db"
    args = [
        "--archive",
        str(path),
        "--simulator",
        "ssm-can",
        "--allow",
        "read",
        "--scenario",
        "multiple_cylinder_misfire",
        "--scenario-step",
        "2",
        "--trigger",
        "roughness_1",
        "count",
        "8",
    ]
    async with peer(args) as client:
        await client.ready()
        tools = await client.tools()
        assert set(tools) == READ
        assert "raw" not in tools
        reply = await client.call("start_logging", profile_id="local")
        assert error_text(reply) == "forbidden"
    assert not path.exists()


async def test_m21_4_control_without_read_keeps_read_tools_hidden(tmp_path):
    path = tmp_path / "control-only.db"
    args = [
        "--archive",
        str(path),
        "--simulator",
        "obd-can",
        "--allow",
        "control",
        "--scenario",
        "healthy",
        "--scenario-step",
        "0",
    ]
    async with peer(args) as client:
        await client.ready()
        tools = await client.tools()
        assert set(tools) == {"start_logging", "stop_logging"}
        assert "raw" not in tools
        status_reply = await client.call("get_status")
        assert error_text(status_reply) == "forbidden"
        started = success(
            await client.call("start_logging", profile_id="local"),
            tools["start_logging"],
        )
        stopped = success(
            await client.call("stop_logging", session_id=started["session_id"]),
            tools["stop_logging"],
        )
        assert stopped["state"] == "stopped"
