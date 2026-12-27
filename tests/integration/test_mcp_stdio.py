"""06.4: exercise the wire in child processes, including untrusted frames."""

import asyncio
import json
import sys
from contextlib import asynccontextmanager
from dataclasses import replace

import pytest
from jsonschema import Draft202012Validator
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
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
from subaru_mcp.storage.sqlite import SQLiteStore

pytestmark = pytest.mark.asyncio
VERSION = "2025-11-25"
MAX = 256 * 1024
MODULE = "subaru_mcp.mcp"
READ = {"get_status", "get_capabilities", "query_samples", "get_stats", "get_events"}
ALL = READ | {"configure_logging", "start_logging", "stop_logging"}
SECRET = "SECRET_MARKER"
FORBIDDEN = [SECRET, "RAW_MARKER", "VIN_MARKER", "PATH_MARKER", "VIRT1", "Traceback"]
INIT = {
    "protocolVersion": VERSION,
    "clientInfo": {"name": "tester", "version": "1"},
    "capabilities": {},
}


@pytest.fixture
def archive(tmp_path):
    path = tmp_path / "PATH_MARKER.db"
    with SQLiteStore(path) as store:
        store.start_session(SessionConfig(SESSION, Protocol.OBD), profile(Protocol.OBD))
        first = replace(sample(0, value=2**53 + 1), raw=("RAW_MARKER",))
        store.append_poll(first, revision=0, event=event_at(first))
        store.append_poll(replace(failure(1), reason=SECRET), revision=0)
        store.finish_session(
            replace(terminal(), state=SessionState.FAILED, failure_reason="VIN_MARKER")
        )
    return ["--archive", str(path), "--session", SESSION]


def simulator(tmp_path, rights="read,control,configure"):
    return [
        "--archive",
        str(tmp_path / "live.db"),
        "--simulator",
        "obd-can",
        "--allow",
        rights,
    ]


class Peer:
    def __init__(self, process):
        self.process = process
        self.seq = 0

    async def send(self, data, reply=True):
        self.process.stdin.write(data + b"\n")
        await self.process.stdin.drain()
        if not reply:
            return None
        line = await asyncio.wait_for(self.process.stdout.readline(), 20)
        assert line and len(line.rstrip(b"\r\n")) <= MAX, (
            "missing or oversized response"
        )
        assert not any(token.encode() in line for token in FORBIDDEN)
        result = json.loads(line.decode())
        assert result["jsonrpc"] == "2.0"
        return result

    async def rpc(self, method, params=None, *, notify=False):
        self.seq += 1
        data = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notify:
            data["id"] = self.seq
        reply = await self.send(json.dumps(data).encode(), not notify)
        if not notify:
            assert reply["id"] == self.seq
        return reply

    async def ready(self):
        init = await self.rpc("initialize", INIT)
        assert init["result"]["protocolVersion"] == VERSION
        await self.rpc("notifications/initialized", notify=True)

    async def tools(self):
        reply = await self.rpc("tools/list")
        return {t["name"]: t for t in reply["result"]["tools"]}

    async def call(self, name, **args):
        return await self.rpc("tools/call", {"name": name, "arguments": args})


@asynccontextmanager
async def peer(args):
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        MODULE,
        *args,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        limit=MAX + 32,
    )
    try:
        yield Peer(process)
    finally:
        if process.returncode is None:
            process.stdin.close()
        try:
            out, err = await asyncio.wait_for(process.communicate(), 15)
        except TimeoutError:
            process.kill()
            await process.wait()
            raise
        assert not out and not err and process.returncode == 0


def success(reply, tool):
    result = reply["result"]
    assert not result["isError"]
    data = result["structuredContent"]
    Draft202012Validator(tool["outputSchema"]).validate(data)
    assert json.loads(result["content"][0]["text"]) == data
    return data


def rejected(reply):
    assert "error" in reply or reply["result"]["isError"]


async def test_a16_official_client(archive):
    params = StdioServerParameters(
        command=sys.executable, args=["-m", MODULE, *archive]
    )
    async with stdio_client(params) as streams, ClientSession(*streams) as client:
        init = await client.initialize()
        assert init.protocolVersion == VERSION
        tools = (await client.list_tools()).tools
        assert {t.name for t in tools} == READ
        for tool in tools:
            for schema in (tool.inputSchema, tool.outputSchema):
                Draft202012Validator.check_schema(schema)
                assert (
                    schema["type"] == "object"
                    and schema["additionalProperties"] is False
                )
        result = await client.call_tool("get_status", {})
        assert (
            not result.isError
            and result.structuredContent["archive_status"] == "finalized"
        )


async def test_a16_invalid_notification_does_not_unlock_tools(tmp_path):
    async with peer(simulator(tmp_path)) as client:
        await client.rpc("initialize", INIT)
        await client.rpc("notifications/initialized", {"_meta": False}, notify=True)
        assert "error" in await client.rpc("tools/list")
        await client.rpc("notifications/initialized", notify=True)
        assert set(await client.tools()) == ALL


async def test_a16_lifecycle(tmp_path):
    async with peer(simulator(tmp_path)) as client:
        rejected(await client.call("start_logging", profile_id="local"))
        rejected(await client.rpc("initialize", {**INIT, "protocolVersion": "unknown"}))
        await client.rpc("notifications/initialized", notify=True)
        rejected(await client.rpc("tools/list"))
        await client.rpc("initialize", INIT)
        rejected(await client.call("start_logging", profile_id="local"))
        await client.rpc("notifications/initialized", notify=True)
        assert set(await client.tools()) == ALL
        rejected(await client.rpc("initialize", INIT))
    assert not (tmp_path / "live.db").exists()


@pytest.mark.parametrize("mode", ["replay", "limited", "full"])
async def test_a17_access(archive, tmp_path, mode):
    args = (
        archive
        if mode == "replay"
        else simulator(
            tmp_path, "read" if mode == "limited" else "read,control,configure"
        )
    )
    async with peer(args) as client:
        await client.ready()
        tools = await client.tools()
        assert set(tools) == (ALL if mode == "full" else READ)
        before = success(await client.call("get_status"), tools["get_status"])
        for name in ("raw", "send_at", "reset_dtc", "sql", "shell", "unknown"):
            assert "error" in await client.call(name, command=SECRET)
        if mode != "full":
            rejected(await client.call("start_logging", profile_id="local"))
            rejected(await client.call("stop_logging", session_id=SESSION))
        for key in (
            "raw",
            "host",
            "port",
            "address",
            "path",
            "sql",
            "permissions",
            "command",
        ):
            rejected(
                await client.call("start_logging", profile_id="local", **{key: SECRET})
            )
        assert success(await client.call("get_status"), tools["get_status"]) == before
    assert not (tmp_path / "live.db").exists()


async def test_a17_rejections_never_open_transport(tmp_path, monkeypatch):
    from subaru_mcp.mcp.__main__ import simulator as profile_for
    from subaru_mcp.mcp.application import Application
    from subaru_mcp.mcp.wire import Endpoint
    from subaru_mcp.recording import RecordingService
    from subaru_mcp.transport.tcp import TcpTransport

    async def forbidden(*args, **kwargs):
        pytest.fail("Rejected MCP input reached the transport")

    monkeypatch.setattr(TcpTransport, "connect", forbidden)
    monkeypatch.setattr(TcpTransport, "write", forbidden)
    path = tmp_path / "forbidden.db"
    rights = frozenset({"read", "configure", "control"})
    async with RecordingService(
        path, profile=profile_for("ssm-can"), permissions=rights
    ) as service:
        before = await service.get_status()
        endpoint = Endpoint(Application(service, rights))
        await endpoint.process(
            json.dumps(
                {"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": INIT}
            ).encode()
        )
        await endpoint.process(
            b'{"jsonrpc":"2.0","method":"notifications/initialized"}'
        )
        assert endpoint.phase == "ready"
        for i, key in enumerate(
            ("raw", "commands", "address", "host", "port", "sql", "path"), 1
        ):
            for name in (key, "start_logging"):
                message = {
                    "jsonrpc": "2.0",
                    "method": "tools/call",
                    "id": i,
                    "params": {
                        "name": name,
                        "arguments": {"profile_id": "local", key: SECRET},
                    },
                }
                rejected(
                    json.loads(await endpoint.process(json.dumps(message).encode()))
                )
        assert before == await service.get_status()
    assert not path.exists()


async def test_a17_live_tools_and_nested_limits(tmp_path):
    async with peer(simulator(tmp_path)) as client:
        await client.ready()
        tools = await client.tools()

        async def invoke(name, **args):
            return success(await client.call(name, **args), tools[name])

        caps = await invoke("get_capabilities")
        assert not caps["discovered"] and caps["mode"] == "simulator"
        sid = (await invoke("start_logging", profile_id="local"))["session_id"]
        assert (await invoke("get_capabilities"))["discovered"]
        base = {"session_id": sid, "expected_revision": "0"}
        for update in (
            {"raw": SECRET},
            {"target_hz": None},
            {"enabled": None},
            {"enabled": 1},
            {"target_hz": True},
            {"target_hz": "10"},
            {"target_hz": 20.1},
            {"priority": "fake"},
            {"parameter_id": "../bad"},
        ):
            rejected(
                await client.call(
                    "configure_logging",
                    **base,
                    overrides=[{"parameter_id": "rpm", **update}],
                )
            )
        status = await invoke("get_status")
        assert status["revision"] == "0" and not status["pending"]
        change = [{"parameter_id": "rpm", "target_hz": 20}]
        conflict = await client.call(
            "configure_logging", session_id=sid, expected_revision="7", overrides=change
        )
        assert conflict["result"]["isError"] and "revision_conflict" in str(conflict)
        assert (await invoke("configure_logging", **base, overrides=change))["accepted"]
        assert (await invoke("stop_logging", session_id=sid))[
            "archive_status"
        ] == "finalized"


async def test_a18_invalid_envelope_before_start(tmp_path):
    async with peer(simulator(tmp_path)) as client:
        await client.ready()
        for meta in (False, [], None, {"progressToken": True}):
            reply = await client.rpc(
                "tools/call",
                {
                    "_meta": meta,
                    "name": "start_logging",
                    "arguments": {"profile_id": "local"},
                },
            )
            assert reply["error"]["code"] == -32602
        assert not (tmp_path / "live.db").exists()


async def test_a18_strict_inputs(archive):
    async with peer(archive) as client:
        await client.ready()
        rejected(
            await client.call("query_samples", session_id=SESSION, parameter_id=None)
        )
        for limit in (True, False, -1, 0, 101, "1", 1.5, None):
            rejected(
                await client.call("query_samples", session_id=SESSION, limit=limit)
            )
        for start in (0, True, "-1", "00", str(2**63), "1.0", None):
            rejected(
                await client.call(
                    "query_samples", session_id=SESSION, from_sequence=start
                )
            )
        for limit in (1, 100):
            assert not (
                await client.call("query_samples", session_id=SESSION, limit=limit)
            )["result"]["isError"]
        for end in ("9999", "10000"):
            reply = await client.call(
                "get_stats", session_id=SESSION, from_sequence="0", to_sequence=end
            )
            assert reply["result"]["isError"] == (end == "10000")
        for key, value in (
            ("parameter_id", "rpm\n"),
            ("session_id", "../db"),
            ("path", SECRET),
            ("sql", SECRET),
        ):
            rejected(
                await client.call(
                    "query_samples", **{"session_id": SESSION, key: value}
                )
            )


async def test_a18_bad_frames_and_recovery(tmp_path):
    async with peer(simulator(tmp_path)) as client:
        await client.ready()
        for bad in (
            b"[]",
            b"{",
            b"\xff",
            b'{"id":1,"id":2}',
            b"[" * 2000 + b"]" * 2000,
            b"NaN",
            b"Infinity",
            b"1e500",
        ):
            assert "error" in await client.send(bad)
        raw = json.dumps(
            {
                "id": 9,
                "jsonrpc": "2.0",
                "method": "tools/call",
                "params": {
                    "name": "start_logging",
                    "arguments": {"profile_id": "local"},
                },
            }
        ).encode()
        assert "error" in await client.send(raw.ljust(MAX + 1))
        assert not (tmp_path / "live.db").exists()
        ping = b'{"jsonrpc":"2.0","method":"ping","id":9}'
        assert (await client.send(ping.ljust(MAX)))["result"] == {}
        assert "error" in await client.send(ping.ljust(MAX + 1))
        assert set(await client.tools()) == ALL


async def test_a18_output_budget():
    from subaru_mcp.mcp.wire import encode_result

    rows = [{"sequence": str(i), "data": "я" * 50000} for i in range(3)]
    result = {"items": rows, "next_key": "3", "archive_status": "finalized"}
    encoded = encode_result(1, result, "sequence")
    assert len(encoded) <= MAX
    page = json.loads(encoded)["result"]["structuredContent"]
    assert page["items"] == rows[:1] and page["next_key"] == "1"
    huge = {**result, "items": [{"sequence": "1", "data": "x" * MAX}]}
    error = json.loads(encode_result(2, huge, "sequence"))["result"]
    assert error["isError"] and "limit_exceeded" in str(error)


async def test_a19_legacy_session_label_stays_local(tmp_path):
    path = tmp_path / "legacy.db"
    label = "VIN_MARKER"
    with SQLiteStore(path) as store:
        store.start_session(SessionConfig(label, Protocol.OBD), ())
        store.finish_session(terminal(session_id=label))
    async with peer(["--archive", str(path), "--session", label]) as client:
        await client.ready()
        tools = await client.tools()
        status = success(await client.call("get_status"), tools["get_status"])
        sid = status["session_id"]
        assert sid and sid != label
        page = await client.call("query_samples", session_id=sid)
        assert success(page, tools["query_samples"])["items"] == []


async def test_a19_redacted_replay(archive):
    async with peer(archive) as client:
        await client.ready()
        tools = await client.tools()

        async def invoke(name, **args):
            return success(await client.call(name, **args), tools[name])

        assert (await invoke("get_status"))["state"] == "failed"
        caps = await invoke("get_capabilities")
        assert caps["mode"] == "replay" and any(
            p["parameter_id"] == "rpm" for p in caps["parameters"]
        )
        samples = await invoke("query_samples", session_id=SESSION)
        first, missing = samples["items"]
        assert first["value"] == {"type": "integer", "value": str(2**53 + 1)}
        assert first["monotonic_ns"] == "1000" and first["timestamp_utc"].endswith(
            ("Z", "+00:00")
        )
        assert missing["value"] is None and missing["failure_kind"] == "no_data"
        events = await invoke("get_events", session_id=SESSION)
        assert events["items"][0]["trigger_sequence"] == "0"
        stat = await invoke(
            "get_stats", session_id=SESSION, from_sequence="0", to_sequence="1"
        )
        assert stat["items"][0]["attempts"] == "2"
        bad = await client.call("get_events", session_id=SECRET)
        assert bad["result"]["isError"] and "wrong_session" in str(bad)
