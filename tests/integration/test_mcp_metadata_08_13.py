"""M08–M13. Hold real work at known boundaries, never race the clock."""

import asyncio

import pytest
from mcp_metadata_helpers import RIGHTS, expected_tasks
from sprint06_oracle import MODES
from test_recording_service import blocked, until

from subaru_mcp.mcp.__main__ import simulator
from subaru_mcp.mcp.application import Application
from subaru_mcp.recording import RecordingService, _run
from subaru_mcp.scheduler.configuration import PollingOverride
from subaru_mcp.storage.sqlite import SQLiteReader, SQLiteStore

pytestmark = pytest.mark.asyncio
CHANGE = {"parameter_id": "rpm", "priority": "normal", "target_hz": 3}
CHANGED = CHANGE | {"interval_ns": "333333334"}


def service(path, mode="obd-can"):
    return RecordingService(path, profile=simulator(mode), permissions=RIGHTS)


def application(svc):
    return Application(svc, RIGHTS, diagnostic_metadata=True)


async def status(app):
    return await app.call("get_status", {})


async def configure(app, sid, revision, *changes):
    return await app.call(
        "configure_logging",
        {
            "session_id": sid,
            "expected_revision": str(revision),
            "overrides": list(changes),
        },
    )


@pytest.mark.parametrize("mode", MODES)
async def test_m08_transitions(tmp_path, monkeypatch, mode):
    async with service(tmp_path / "run.db", mode) as svc, asyncio.TaskGroup() as group:
        app = application(svc)
        async with blocked(monkeypatch, "start_session") as (gate, _):
            start = group.create_task(svc.start_logging("local"))
            await asyncio.wait_for(gate.entered.wait(), 10)
            initial = await status(app)
            assert initial["state"] == "starting" and initial["active_tasks"] is None
        sid = await start
        running = await status(app)
        assert running["state"] == "running" and running[
            "active_tasks"
        ] == expected_tasks(mode)
        async with blocked(monkeypatch, "finish_session") as (gate, _):
            stop = group.create_task(svc.stop_logging(sid))
            await asyncio.wait_for(gate.entered.wait(), 10)
            stopping = await status(app)
            assert stopping["state"] == "stopping" and stopping["active_tasks"] is None
        assert await stop == "stopped"
        final = await status(app)
        assert final["state"] == "stopped" and final["active_tasks"] is None


async def test_m09_m10_pending_applied_committed(tmp_path, monkeypatch):
    path = tmp_path / "boundary.db"
    old = expected_tasks("obd-can")
    new = [*old[:-1], CHANGED]
    async with (
        service(path) as svc,
        blocked(monkeypatch, "append_poll") as (poll, _),
        blocked(monkeypatch, "append_revision") as (write, _),
    ):
        app = application(svc)
        sid = await svc.start_logging("local")
        await asyncio.wait_for(poll.entered.wait(), 10)
        assert await configure(app, sid, 0, CHANGE) == {
            "accepted": True,
            "revision": "0",
        }
        pending = await status(app)
        assert pending["revision"] == "0" and pending["pending"]
        assert pending["active_tasks"] == old
        with pytest.raises(RuntimeError, match="busy"):
            await configure(app, sid, 0, CHANGE)
        assert await status(app) == pending
        poll.release.set()
        await asyncio.wait_for(write.entered.wait(), 10)
        applied = await status(app)
        assert applied["revision"] == "1" and not applied["pending"]
        assert applied["committed_revision"] == "0" and applied["active_tasks"] == new
        write.release.set()
        await until(svc, lambda s: s.committed_revision == 1)
        committed = await status(app)
        assert committed["revision"] == committed["committed_revision"] == "1"
        assert committed["active_tasks"] == new
        await svc.stop_logging(sid)
    with SQLiteReader(path) as reader:
        first, last = reader.read_revisions(sid)
        assert (first.revision, last.revision) == (0, 1)
        rpm = next(t for t in last.tasks if t.parameter_id == "rpm")
        assert (rpm.interval_ns, rpm.priority.value) == (333333334, "normal")


async def test_m11_m12_empty_noop_reenable(tmp_path):
    async with service(tmp_path / "empty.db") as svc:
        app = application(svc)
        sid = await svc.start_logging("local")
        caps = await app.call("get_capabilities", {})
        off = [
            {"parameter_id": t["parameter_id"], "enabled": False}
            for t in expected_tasks("obd-can")
        ]
        assert (await configure(app, sid, 0, *off))["accepted"]
        await until(svc, lambda s: s.committed_revision == 1)
        assert (await status(app))["active_tasks"] == []
        assert (await configure(app, sid, 1, *off))["accepted"]
        await until(svc, lambda s: not s.pending)
        idle = await status(app)
        assert idle["revision"] == "1" and idle["active_tasks"] == []
        assert await app.call("get_capabilities", {}) == caps
        await configure(app, sid, 1, dict(CHANGE, enabled=True))
        await until(svc, lambda s: s.committed_revision == 2)
        assert (await status(app))["active_tasks"] == [CHANGED]


async def test_m12_invalid_changes(tmp_path):
    async with service(tmp_path / "reject.db") as svc:
        app = application(svc)
        sid = await svc.start_logging("local")
        with pytest.raises(ValueError, match="revision_conflict"):
            await configure(app, sid, 7, CHANGE)
        for hz in (0, 0.09, 21):
            with pytest.raises(ValueError):
                await configure(app, sid, 0, dict(CHANGE, target_hz=hz))
        with pytest.raises(ValueError, match="limit_exceeded"):
            svc.configure_logging(sid, 0, (PollingOverride("rpm", enabled=False),) * 33)
        with pytest.raises(ValueError, match="limit_exceeded"):
            await configure(
                app,
                sid,
                0,
                *(
                    {"parameter_id": name, "target_hz": 20}
                    for name in ("load", "coolant", "rpm")
                ),
            )
        current = await status(app)
        assert current["revision"] == "0" and not current["pending"]
        assert current["active_tasks"] == expected_tasks("obd-can")


@pytest.mark.parametrize("after_discovery", [False, True])
async def test_m13_failed_and_restart(tmp_path, monkeypatch, after_discovery):
    async def reject_discovery(*args):
        raise OSError("discovery")

    def reject_storage(*args, **kwargs):
        raise OSError("storage")

    async with service(tmp_path / "restart.db") as svc:
        app = application(svc)
        first = await svc.start_logging("local")
        await configure(app, first, 0, CHANGE)
        await until(svc, lambda s: s.committed_revision == 1)
        await svc.stop_logging(first)
        with monkeypatch.context() as patch:
            if after_discovery:
                patch.setattr(SQLiteStore, "start_session", reject_storage)
            else:
                patch.setattr(_run, "discover", reject_discovery)
            with pytest.raises(
                OSError, match="storage" if after_discovery else "discovery"
            ):
                await svc.start_logging("local")
        failed = await status(app)
        assert failed["state"] == "failed" and failed["active_tasks"] is None
        assert failed["session_id"] != first and failed["revision"] is None
        caps = await app.call("get_capabilities", {})
        assert caps["discovered"] is after_discovery
        assert {p["reason_code"] for p in caps["parameters"]} == (
            {"bit_set"} if after_discovery else {"not_discovered"}
        )
        last = await svc.start_logging("local")
        assert last not in (first, failed["session_id"])
        fresh = await status(app)
        assert fresh["revision"] == "0" and fresh["active_tasks"] == expected_tasks(
            "obd-can"
        )
        assert {
            p["reason_code"]
            for p in (await app.call("get_capabilities", {}))["parameters"]
        } == {"bit_set"}
