"""M01–M04. Isolate clients and validate the actual published schemas."""

import asyncio
import json
import sys
from copy import deepcopy

import pytest
from jsonschema import Draft202012Validator, ValidationError
from mcp_metadata_helpers import RIGHTS, LocalPeer
from test_mcp_stdio import ALL, MODULE, READ, peer, rejected, simulator, success

from subaru_mcp.mcp.__main__ import simulator as profile
from subaru_mcp.recording import RecordingService

pytestmark = pytest.mark.asyncio
METADATA = {"get_status", "get_capabilities"}
STATUS = {
    "session_id",
    "protocol",
    "state",
    "revision",
    "pending",
    "committed_revision",
    "committed_polls",
    "archive_status",
}


async def test_m01_legacy_m02_flag(tmp_path):
    for enabled in (False, True):
        args = simulator(tmp_path) + (["--diagnostic-metadata"] if enabled else [])
        async with peer(args) as client:
            await client.ready()
            tools = await client.tools()
            assert set(tools) == ALL
            for name in METADATA:
                result = success(await client.call(name), tools[name])
                assert ("reason_code" in json.dumps(tools[name])) == (
                    enabled and name == "get_capabilities"
                )
                assert ("active_tasks" in json.dumps(tools[name])) == (
                    enabled and name == "get_status"
                )
                if name == "get_status":
                    assert set(result) == STATUS | (
                        {"active_tasks", "rule_status", "failure_category"}
                        if enabled
                        else set()
                    )
                else:
                    assert result["parameters"]
                    for p in result["parameters"]:
                        assert set(p) == {"parameter_id", "unit", "status"} | (
                            {"reason_code"} if enabled else set()
                        )
                rejected(await client.call(name, diagnostic_metadata=True))


async def test_m02_replay_rejects_flag(tmp_path):
    path = tmp_path / "missing.db"
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        MODULE,
        "--archive",
        str(path),
        "--session",
        "missing",
        "--diagnostic-metadata",
        stdin=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        await asyncio.wait_for(proc.communicate(), 15)
        assert proc.returncode == 2 and not path.exists()
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


async def test_m03_rights(tmp_path):
    rights = RIGHTS - {"read"}
    async with RecordingService(
        tmp_path / "unused.db", profile=profile("obd-can"), permissions=rights
    ) as svc:
        client = LocalPeer(svc, rights=rights)
        await client.ready()
        assert set(await client.tools()) == ALL - READ
        for name in METADATA:
            result = (await client.call(name))["result"]
            assert result["isError"] and result["content"][0]["text"] == "forbidden"
        for method in (svc.get_status_and_tasks, svc.get_extended_parameters):
            with pytest.raises(PermissionError, match="forbidden"):
                method()


@pytest.mark.parametrize("first", [True, False])
async def test_m03_isolation_m04_contract(tmp_path, first):
    async with RecordingService(
        tmp_path / "unused.db", profile=profile("obd-can"), permissions=RIGHTS
    ) as svc:
        peers = {}
        schemas = {}
        for flag in (first, not first):
            client = LocalPeer(svc, extended=flag)
            await client.ready()
            peers[flag] = client
            schemas[flag] = await client.tools()
            assert set(schemas[flag]) == ALL
        for name in ALL:
            old, new = schemas[False][name], schemas[True][name]
            assert old["inputSchema"] == new["inputSchema"]
            assert (old["outputSchema"] != new["outputSchema"]) == (name in METADATA)
        for flag in (first, not first, first):
            client = peers[flag]
            assert await client.tools() == schemas[flag]
            for name in METADATA:
                tool = schemas[flag][name]
                schema = tool["outputSchema"]
                Draft202012Validator.check_schema(schema)
                data = success(await client.call(name), tool)
                status = name == "get_status"
                key = "active_tasks" if status else "reason_code"
                assert (key in (data if status else data["parameters"][0])) == flag
                if not flag:
                    continue
                validator = Draft202012Validator(schema)
                for change in ("missing", "extra", "invalid"):
                    bad = deepcopy(data)
                    target = bad if status else bad["parameters"][0]
                    if change == "missing":
                        del target[key]
                    elif change == "extra":
                        target["private"] = "PRIVATE_MARKER"
                    else:
                        target[key] = [] if status else "unsupported_reason"
                    with pytest.raises(ValidationError):
                        validator.validate(bad)
