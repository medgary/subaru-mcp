"""M23.1 CLI rule validation for every supported ID and both bounds."""

import pytest
from mcp_visibility_helpers import wait_status
from test_mcp_stdio import peer, success

pytestmark = pytest.mark.asyncio

READ = {"get_status", "get_capabilities", "query_samples", "get_events", "get_stats"}

OBD_RULES = [
    ("obd-can", "rpm", "rpm", 0),
    ("obd-can", "rpm", "rpm", 16383),
    ("obd-can", "coolant", "C", -40),
    ("obd-can", "coolant", "C", 215),
    ("obd-can", "load", "%", 0),
    ("obd-can", "load", "%", 100),
]
SSM_RULES = [
    (mode, f"roughness_{index}", "count", threshold)
    for mode in ("ssm-can", "ssm-kline")
    for index in range(1, 5)
    for threshold in (0, 255)
]


@pytest.mark.parametrize("mode,parameter_id,unit,threshold", OBD_RULES + SSM_RULES)
async def test_m23_1_cli_accepts_all_ids_units_and_both_bounds(
    tmp_path, mode, parameter_id, unit, threshold
):
    path = tmp_path / f"{mode}-{parameter_id}-{threshold}.db"
    args = [
        "--archive",
        str(path),
        "--simulator",
        mode,
        "--allow",
        "read",
        "--trigger",
        parameter_id,
        unit,
        str(threshold),
    ]
    async with peer(args) as client:
        await client.ready()
        tools = await client.tools()
        assert set(tools) == READ
        assert "raw" not in tools
        idle = success(await client.call("get_status"), tools["get_status"])
        assert idle["state"] == "idle"
    assert not path.exists()


async def test_m23_1_known_unsupported_id_is_valid_cli_but_unavailable(tmp_path):
    path = tmp_path / "unsupported-rule.db"
    args = [
        "--archive",
        str(path),
        "--simulator",
        "ssm-can",
        "--allow",
        "read,control,configure",
        "--diagnostic-metadata",
        "--scenario",
        "unsupported_parameter",
        "--scenario-step",
        "1",
        "--trigger",
        "roughness_4",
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
        sid = started["session_id"]
        running = await wait_status(
            client,
            tools,
            lambda s: (
                s["state"] == "running"
                and int(s["committed_polls"]) >= 1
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
        fourth = next(
            p for p in caps["parameters"] if p["parameter_id"] == "roughness_4"
        )
        assert (fourth["status"], fourth["reason_code"]) == (
            "unsupported",
            "bit_clear",
        )
        stopped = success(
            await client.call("stop_logging", session_id=sid),
            tools["stop_logging"],
        )
        assert stopped["state"] == "stopped"
