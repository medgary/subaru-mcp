"""M14–M15. Message bounds and full stdio → archive → Replay round trips."""

import json

import pytest
from mcp_metadata_helpers import LocalPeer, expected_tasks
from sprint06_oracle import MODES, check_archive, check_sample
from test_mcp_stdio import ALL, READ, peer, success
from test_sprint_06_integration_final import RIGHTS, await_status, invoke, walk

from subaru_mcp.mcp.wire import MAX_BYTES, encode_result
from subaru_mcp.replay import ReplaySession
from subaru_mcp.storage.sqlite import SQLiteReader


def test_m14_unpageable_limit():
    # The payload appears twice. Choose an id making the actual frame length even.
    key = 1
    size = len(encode_result(key, {"value": ""}))
    if size % 2:
        key = 10
        size += 1
    value = "x" * ((MAX_BYTES - size) // 2)
    frame = encode_result(key, {"value": value})
    assert len(frame) == MAX_BYTES and not json.loads(frame)["result"]["isError"]
    error = encode_result(key, {"value": value + "PRIVATE_OVERFLOW"})
    assert b"PRIVATE_OVERFLOW" not in error
    assert json.loads(error)["result"] == {
        "isError": True,
        "content": [{"type": "text", "text": "limit_exceeded"}],
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES)
async def test_m15_stdio_archive_replay(tmp_path, mode):
    path = tmp_path / "PATH_MARKER.db"
    _, ids, changed = MODES[mode]
    args = [
        "--archive",
        str(path),
        "--simulator",
        mode,
        "--allow",
        RIGHTS,
        "--diagnostic-metadata",
    ]
    async with peer(args) as client:
        await client.ready()
        tools = await client.tools()
        assert set(tools) == ALL
        caps = await invoke(client, tools, "get_capabilities")
        assert not caps["discovered"]
        assert all(p["reason_code"] == "not_discovered" for p in caps["parameters"])
        idle = await invoke(client, tools, "get_status")
        assert idle["state"] == "idle" and idle["active_tasks"] is None
        started = await invoke(client, tools, "start_logging", profile_id="local")
        sid = started["session_id"]
        initial = await await_status(
            client, tools, mode, "first poll", lambda s: int(s["committed_polls"]) > 0
        )
        assert initial["state"] == "running" and initial["revision"] == "0"
        assert initial["active_tasks"] == expected_tasks(mode)
        caps = await invoke(client, tools, "get_capabilities")
        assert caps["parameters"] == [
            {
                "parameter_id": name,
                "unit": unit,
                "status": "supported",
                "reason_code": "bit_set",
            }
            for name, (unit, _) in ids.items()
        ]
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
            "applied",
            lambda s: (
                s["revision"] == s["committed_revision"] == "1" and not s["pending"]
            ),
        )
        assert applied["active_tasks"] == expected_tasks(mode, changed=True)
        await await_status(
            client,
            tools,
            mode,
            "new polls",
            lambda s: (
                int(s["committed_polls"])
                >= int(applied["committed_polls"]) + 4 * len(ids)
            ),
        )
        assert await invoke(client, tools, "stop_logging", session_id=sid) == {
            "state": "stopped",
            "archive_status": "finalized",
        }
        final = await invoke(client, tools, "get_status")
        assert final["state"] == "stopped" and final["active_tasks"] is None

    with SQLiteReader(path) as reader:
        revisions = list(reader.read_revisions(sid))
        polls = list(reader.read_polls(sid))
        check_archive(mode, sid, final, reader.read_session(sid), revisions, polls)
        for snapshot, revision in zip((initial, applied), revisions, strict=True):
            assert [
                (t["parameter_id"], t["interval_ns"], t["priority"])
                for t in snapshot["active_tasks"]
            ] == sorted(
                (t.parameter_id, str(t.interval_ns), t.priority.value)
                for t in revision.tasks
            )

    async with peer(["--archive", str(path), "--session", sid]) as client:
        await client.ready()
        tools = await client.tools()
        assert set(tools) == READ
        assert all(
            key not in json.dumps(tools)
            for key in (
                "reason_code",
                "active_tasks",
                "rule_status",
                "failure_category",
            )
        )
        legacy = await invoke(client, tools, "get_status")
        assert all(
            key not in legacy
            for key in ("active_tasks", "rule_status", "failure_category")
        )
        assert legacy == {
            key: value
            for key, value in final.items()
            if key not in {"active_tasks", "rule_status", "failure_category"}
        }
        caps = await invoke(client, tools, "get_capabilities")
        assert all(
            p["status"] == "historical" and "reason_code" not in p
            for p in caps["parameters"]
        )
        pages, _ = await walk(
            client, tools, "query_samples", "from_sequence", sid, 5, len(polls) + 1
        )
        items = [item for page in pages for item in page["items"]]
        for item, poll in zip(items, polls, strict=True):
            check_sample(item, poll)

    with ReplaySession(path, sid) as session:
        internal = LocalPeer(session, extended=True)
        await internal.ready()
        assert await internal.tools() == tools
        for name, expected in (("get_status", legacy), ("get_capabilities", caps)):
            assert success(await internal.call(name), tools[name]) == expected
    path.unlink()
