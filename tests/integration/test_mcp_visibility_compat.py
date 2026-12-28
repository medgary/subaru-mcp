"""M20. Compatibility, isolation, real stdio and private-data boundaries."""

import json
from copy import deepcopy
from dataclasses import replace

import pytest
from jsonschema import Draft202012Validator
from mcp_metadata_helpers import RIGHTS, LocalPeer, expected_tasks
from mcp_visibility_helpers import (
    EXTENDED_STATUS_KEYS,
    LEGACY_STATUS_KEYS,
    assert_no_markers,
    assert_same_json,
    wait_status,
)
from pydantic import ValidationError
from test_mcp_stdio import ALL, READ, peer, success
from test_scheduler_acceptance import definitions

from subaru_mcp.mcp.__main__ import simulator
from subaru_mcp.mcp.models import ExtendedStatus
from subaru_mcp.recording import RecordingService, SimulatorProfile, _run
from subaru_mcp.registry.model import ParameterRegistry, Protocol
from subaru_mcp.telemetry.capture import ThresholdRule

pytestmark = pytest.mark.asyncio

FORBIDDEN_MARKERS = (
    "private_rule_marker",
    "PRIVATE_NAME_MARKER",
    "PRIVATE_DESCRIPTION_MARKER",
    "PRIVATE_SOURCE_MARKER",
    "PRIVATE_EXCEPTION_MARKER",
    "PRIVATE_PATH_MARKER",
    "PRIVATE_KEY_MARKER",
    "RuntimeError",
    "TransportDisconnected",
    "OperationalError",
    "Traceback",
)


@pytest.mark.parametrize("first", [True, False])
async def test_m20_1_two_models_in_one_process(tmp_path, first):
    async with RecordingService(
        tmp_path / "unused.db",
        profile=simulator("obd-can"),
        permissions=RIGHTS,
    ) as svc:
        clients = {}
        schemas = {}
        for flag in (first, not first):
            client = LocalPeer(svc, extended=flag)
            await client.ready()
            clients[flag] = client
            schemas[flag] = await client.tools()
            assert set(schemas[flag]) == ALL
        for flag in (first, not first, first):
            client = clients[flag]
            tools = schemas[flag]
            assert await client.tools() == tools
            data = success(await client.call("get_status"), tools["get_status"])
            assert set(data) == LEGACY_STATUS_KEYS | (
                EXTENDED_STATUS_KEYS if flag else set()
            )
            if flag:
                assert data["rule_status"] is None
                assert data["failure_category"] is None
                assert data["active_tasks"] is None
            else:
                assert EXTENDED_STATUS_KEYS.isdisjoint(data)
            caps = success(
                await client.call("get_capabilities"),
                tools["get_capabilities"],
            )
            assert all(("reason_code" in p) == flag for p in caps["parameters"])

        for name in ALL:
            old, new = schemas[False][name], schemas[True][name]
            assert old["inputSchema"] == new["inputSchema"]
            if name == "get_capabilities":
                assert "reason_code" in json.dumps(new["outputSchema"])
                assert "rule_status" not in json.dumps(new["outputSchema"])
                assert "failure_category" not in json.dumps(new["outputSchema"])
            elif name == "get_status":
                for key in EXTENDED_STATUS_KEYS:
                    assert key not in json.dumps(old["outputSchema"])
                    assert key in json.dumps(new["outputSchema"])
            else:
                assert old["outputSchema"] == new["outputSchema"]


async def test_m20_1_stdio_modes_keep_the_strict_old_contract(tmp_path):
    path = tmp_path / "PATH_MARKER.db"
    base = [
        "--archive",
        str(path),
        "--simulator",
        "obd-can",
        "--allow",
        "read,control,configure",
    ]
    async with peer(base + ["--diagnostic-metadata"]) as client:
        await client.ready()
        tools = await client.tools()
        assert set(tools) == ALL
        status_schema = json.dumps(tools["get_status"]["outputSchema"])
        for key in EXTENDED_STATUS_KEYS:
            assert key in status_schema
        caps_schema = json.dumps(tools["get_capabilities"]["outputSchema"])
        assert "reason_code" in caps_schema
        assert "rule_status" not in caps_schema
        assert "failure_category" not in caps_schema
        idle = success(await client.call("get_status"), tools["get_status"])
        assert set(idle) == LEGACY_STATUS_KEYS | EXTENDED_STATUS_KEYS
        assert idle["state"] == "idle"
        assert idle["rule_status"] is None
        assert idle["failure_category"] is None
        assert idle["active_tasks"] is None
        started = success(
            await client.call("start_logging", profile_id="local"),
            tools["start_logging"],
        )
        sid = started["session_id"]
        running = await wait_status(
            client,
            tools,
            lambda s: s["state"] == "running" and int(s["committed_polls"]) > 0,
        )
        assert running["rule_status"] == "disabled"
        assert running["failure_category"] is None
        assert running["active_tasks"] == expected_tasks("obd-can")
        assert success(
            await client.call("stop_logging", session_id=sid),
            tools["stop_logging"],
        ) == {"state": "stopped", "archive_status": "finalized"}
        final = success(await client.call("get_status"), tools["get_status"])
        assert final["state"] == "stopped"
        assert final["rule_status"] == "disabled"
        assert final["failure_category"] is None
        assert final["active_tasks"] is None

    async with peer(base) as client:
        await client.ready()
        tools = await client.tools()
        assert set(tools) == ALL
        rendered = json.dumps(tools)
        for token in EXTENDED_STATUS_KEYS | {"reason_code"}:
            assert token not in rendered
        legacy_idle = success(await client.call("get_status"), tools["get_status"])
        assert set(legacy_idle) == LEGACY_STATUS_KEYS
        assert legacy_idle == {
            key: value for key, value in idle.items() if key not in EXTENDED_STATUS_KEYS
        }
        normal_tools = tools

    async with peer(["--archive", str(path), "--session", sid]) as client:
        await client.ready()
        tools = await client.tools()
        assert set(tools) == READ
        rendered = json.dumps(tools)
        for token in EXTENDED_STATUS_KEYS | {"reason_code"}:
            assert token not in rendered
        legacy_final = success(await client.call("get_status"), tools["get_status"])
        assert set(legacy_final) == LEGACY_STATUS_KEYS
        assert legacy_final == {
            key: value
            for key, value in final.items()
            if key not in EXTENDED_STATUS_KEYS
        }
        for name in READ:
            assert tools[name]["inputSchema"] == normal_tools[name]["inputSchema"]
            assert tools[name]["outputSchema"] == normal_tools[name]["outputSchema"]
    path.unlink()


async def test_m20_3_private_markers_stay_inside_the_service_boundary(
    tmp_path, monkeypatch
):
    base = definitions().get("rpm")
    marked = replace(
        base,
        name="PRIVATE_NAME_MARKER",
        description="PRIVATE_DESCRIPTION_MARKER",
        source="PRIVATE_SOURCE_MARKER",
    )
    registry = ParameterRegistry((marked,))
    rule = ThresholdRule("private_rule_marker", "rpm", 500)
    path = tmp_path / "PRIVATE_PATH_MARKER.db"
    profile = SimulatorProfile(
        "local", Protocol.OBD, "6", registry, ("rpm",), rule=rule
    )
    async with RecordingService(
        path,
        profile=profile,
        permissions=RIGHTS,
    ) as svc:
        stored = svc._profile.registry.get("rpm")
        assert "PRIVATE_NAME_MARKER" in stored.name
        assert "PRIVATE_DESCRIPTION_MARKER" in stored.description
        assert "PRIVATE_SOURCE_MARKER" in stored.source
        assert svc._profile.rule is rule
        assert "PRIVATE_PATH_MARKER" in str(svc._path)

        client = LocalPeer(svc, extended=True)
        await client.ready()
        tools = await client.tools()
        start_reply = await client.call("start_logging", profile_id="local")
        started = success(start_reply, tools["start_logging"])
        sid = started["session_id"]
        running = await wait_status(
            client,
            tools,
            lambda s: s["state"] == "running" and int(s["committed_polls"]) > 0,
        )
        assert running["rule_status"] == "unavailable"
        assert running["failure_category"] is None
        caps_reply = await client.call("get_capabilities")
        caps = success(caps_reply, tools["get_capabilities"])
        assert caps["parameters"] == [
            {
                "parameter_id": "rpm",
                "unit": "rpm",
                "status": "supported",
                "reason_code": "bit_set",
            }
        ]
        status_reply = await client.call("get_status")
        for reply in (start_reply, status_reply, caps_reply):
            assert_same_json(reply)

        bad = deepcopy(running)
        bad["private"] = "PRIVATE_KEY_MARKER"
        assert bad != running
        validator = Draft202012Validator(tools["get_status"]["outputSchema"])
        assert not validator.is_valid(bad)
        with pytest.raises(ValidationError):
            ExtendedStatus.model_validate(bad)

        stop_reply = await client.call("stop_logging", session_id=sid)
        assert not stop_reply["result"]["isError"]
        stopped = success(await client.call("get_status"), tools["get_status"])
        assert stopped["state"] == "stopped"
        assert stopped["rule_status"] == "unavailable"
        assert stopped["failure_category"] is None
        for reply in (
            start_reply,
            status_reply,
            caps_reply,
            stop_reply,
            await client.call("get_status"),
        ):
            assert_no_markers(reply, FORBIDDEN_MARKERS)

        async def fail(*args, **kwargs):
            raise RuntimeError("PRIVATE_EXCEPTION_MARKER PRIVATE_PATH_MARKER")

        with monkeypatch.context() as patch:
            patch.setattr(_run, "discover", fail)
            error_reply = await client.call("start_logging", profile_id="local")
            assert error_reply["result"]["isError"]
            assert_no_markers(error_reply, FORBIDDEN_MARKERS)
            failed_status_reply = await client.call("get_status")
        failed = success(failed_status_reply, tools["get_status"])
        assert failed["state"] == "failed"
        assert failed["failure_category"] == "discovery"
        assert failed["rule_status"] is None
        assert failed["active_tasks"] is None
        assert "error_type" not in failed
        assert "PRIVATE_EXCEPTION_MARKER" in str(svc._run.error)
        assert "PRIVATE_PATH_MARKER" in str(svc._run.error)
        assert type(svc._run.error).__name__ == "RuntimeError"
        assert_no_markers(failed_status_reply, FORBIDDEN_MARKERS)
        assert "structuredContent" not in error_reply["result"]
        assert_same_json(failed_status_reply)


async def test_m20_3_without_read_tools_are_hidden_and_forbidden(tmp_path):
    rights = frozenset({"control", "configure"})
    async with RecordingService(
        tmp_path / "unused.db",
        profile=simulator("obd-can"),
        permissions=rights,
    ) as svc:
        client = LocalPeer(svc, extended=True, rights=rights)
        await client.ready()
        tools = await client.tools()
        assert set(tools) == ALL - READ
        for name in ("get_status", "get_capabilities", "query_samples", "get_events"):
            reply = await client.call(name)
            result = reply["result"]
            assert result["isError"]
            assert "structuredContent" not in result
            assert result["content"][0]["text"] == "forbidden"
        with pytest.raises(PermissionError, match="forbidden"):
            svc.get_status_and_tasks()
        with pytest.raises(PermissionError, match="forbidden"):
            await svc.get_status()
