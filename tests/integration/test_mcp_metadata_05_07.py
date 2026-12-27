"""M05–M07. Discovery, legacy reasons and public filtering."""

import json
from dataclasses import replace

import pytest
from mcp_metadata_helpers import RIGHTS, LocalPeer
from sprint06_oracle import MODES
from test_mcp_stdio import success

from subaru_mcp.mcp.__main__ import simulator
from subaru_mcp.recording import RecordingService
from subaru_mcp.recording._run import RecordingRun
from subaru_mcp.registry.capability import CapabilityStatus, ResolvedParameter
from subaru_mcp.registry.model import ParameterRegistry
from subaru_mcp.registry.resolved_catalog import ResolvedParameterCatalog

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize("mode", MODES)
async def test_m05_m07_discovery(tmp_path, mode):
    async with RecordingService(
        tmp_path / "run.db", profile=simulator(mode), permissions=RIGHTS
    ) as svc:
        client = LocalPeer(svc)
        await client.ready()
        tools = await client.tools()
        initial = success(await client.call("get_status"), tools["get_status"])
        assert initial["state"] == "idle" and initial["active_tasks"] is None
        for discovered, state, reason in [
            (False, "unknown", "not_discovered"),
            (True, "supported", "bit_set"),
        ]:
            if discovered:
                await svc.start_logging("local")
            caps = success(
                await client.call("get_capabilities"), tools["get_capabilities"]
            )
            assert caps["discovered"] is discovered
            assert caps["parameters"] == [
                {
                    "parameter_id": name,
                    "unit": unit,
                    "status": state,
                    "reason_code": reason,
                }
                for name, (unit, _) in MODES[mode][1].items()
            ]


async def test_m05_legacy_reason_m14_privacy(tmp_path, monkeypatch):
    path = tmp_path / "PRIVATE_PATH.db"
    base = simulator("obd-can")
    definitions = [
        replace(
            p,
            name="PRIVATE_NAME",
            description="PRIVATE_DESCRIPTION",
            source="PRIVATE_SOURCE",
            unit="PRIVATE_UNIT",
        )
        for p in base.registry.for_protocol(base.protocol)
    ]
    profile = replace(base, registry=ParameterRegistry(definitions))
    async with RecordingService(path, profile=profile, permissions=RIGHTS) as svc:
        run = RecordingRun(path, profile)
        svc._run = run
        client = LocalPeer(svc)
        await client.ready()
        tools = await client.tools()
        replies = []
        for reason in ("bit_set PRIVATE_REASON", "PRIVATE_OTHER"):
            run.catalog = ResolvedParameterCatalog(
                ResolvedParameter(p, CapabilityStatus.SUPPORTED, reason)
                for p in definitions
            )
            for name in ("get_capabilities", "get_status"):
                reply = await client.call(name)
                assert "PRIVATE_" not in json.dumps(reply)
                data = success(reply, tools[name])
                if name == "get_capabilities":
                    assert data["discovered"] and data["parameters"]
                    assert all(
                        p["reason_code"] == "reason_unavailable" and p["unit"] is None
                        for p in data["parameters"]
                    )
                    replies.append(data)
                error = await client.call(name, private="PRIVATE_INPUT")
                assert error["result"]["isError"] and "PRIVATE_" not in json.dumps(
                    error
                )
        assert replies[0] == replies[1]

        def unavailable():
            raise OSError("PRIVATE_EXCEPTION")

        monkeypatch.setattr(svc, "get_extended_parameters", unavailable)
        failure = await client.call("get_capabilities")
        assert failure["result"]["isError"] and "PRIVATE_" not in json.dumps(failure)
        assert failure["result"]["content"][0]["text"] == "archive_unavailable"
    assert not path.exists()
