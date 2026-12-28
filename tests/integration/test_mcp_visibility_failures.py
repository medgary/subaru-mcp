"""M19. Primary failure category, preserving the original exception."""

import asyncio
import sqlite3

import pytest
from mcp_metadata_helpers import LocalPeer
from mcp_visibility_helpers import error_text, status_via_mcp, wait_status
from test_mcp_stdio import success
from test_recording_service import blocked, service, until

from subaru_mcp.collector.executor import DiagnosticReadingExecutor
from subaru_mcp.exceptions import TransportDisconnected
from subaru_mcp.recording import _run
from subaru_mcp.recording._simulator import SimulatorProfile
from subaru_mcp.simulator.server import SimulatorServer
from subaru_mcp.storage.sqlite import SQLiteReader, SQLiteStore
from subaru_mcp.telemetry.capture import ThresholdRule

pytestmark = pytest.mark.asyncio
READY = ThresholdRule("rpm", "rpm", 5000)


@pytest.fixture
def servers(monkeypatch):
    seen = []
    original = SimulatorServer.start

    async def observe(server):
        seen.append(server)
        await original(server)

    monkeypatch.setattr(SimulatorServer, "start", observe)
    yield seen


async def test_m19_1_discovery_failure_is_discovery_before_capture(
    tmp_path, monkeypatch
):
    async def fail(*args, **kwargs):
        raise OSError("discovery unavailable")

    monkeypatch.setattr(_run, "discover", fail)
    async with service(tmp_path / "discovery.db", rule=READY) as svc:
        client = LocalPeer(svc, extended=True)
        await client.ready()
        tools = await client.tools()
        reply = await client.call("start_logging", profile_id="local")
        assert reply["result"]["isError"]
        failed = await wait_status(client, tools, lambda s: s["state"] == "failed")
        assert failed["rule_status"] is None
        assert failed["failure_category"] == "discovery"
        assert failed["active_tasks"] is None
        assert failed["archive_status"] is None
        assert failed["committed_revision"] is None
        assert failed["committed_polls"] == "0"
        assert (await svc.get_status()).error_type == "OSError"


async def test_m19_1_preparation_failure_after_discovery_is_unknown(
    tmp_path, monkeypatch, servers
):
    def fail(self, catalog, now):
        raise RuntimeError("schedule preparation failed")

    monkeypatch.setattr(SimulatorProfile, "schedule", fail)
    async with service(tmp_path / "prepare.db", rule=READY) as svc:
        client = LocalPeer(svc, extended=True)
        await client.ready()
        tools = await client.tools()
        reply = await client.call("start_logging", profile_id="local")
        assert reply["result"]["isError"]
        failed = await wait_status(client, tools, lambda s: s["state"] == "failed")
        assert len(servers) == 1
        assert svc._run.catalog is not None, "discovery must have completed"
        assert failed["rule_status"] is None
        assert failed["failure_category"] == "unknown"
        assert failed["active_tasks"] is None
        assert failed["archive_status"] is None
        assert failed["committed_revision"] is None


async def test_m19_1_transport_loss_during_poll_is_collection(tmp_path, monkeypatch):
    send = SimulatorServer._send_response

    async def disconnect(server, writer, *args):
        if server.commands.count("010C") == 2:
            writer.close()
            return
        await send(server, writer, *args)

    monkeypatch.setattr(SimulatorServer, "_send_response", disconnect)
    async with service(tmp_path / "transport.db", rule=READY) as svc:
        client = LocalPeer(svc, extended=True)
        await client.ready()
        tools = await client.tools()
        started = success(
            await client.call("start_logging", profile_id="local"),
            tools["start_logging"],
        )
        assert started["state"] == "running"
        failed = await wait_status(client, tools, lambda s: s["state"] == "failed")
        assert failed["rule_status"] == "ready"
        assert failed["failure_category"] == "collection"
        assert failed["archive_status"] == "finalized"
        assert failed["active_tasks"] is None
        assert (await svc.get_status()).error_type == "TransportDisconnected"


async def test_m19_1_isolated_owner_cleanup_failure_is_unknown(tmp_path, monkeypatch):
    close = SimulatorServer.close

    async def fail_after_close(server):
        await close(server)
        raise OSError("cleanup failed")

    monkeypatch.setattr(SimulatorServer, "close", fail_after_close)
    async with service(tmp_path / "cleanup.db", rule=READY) as svc:
        client = LocalPeer(svc, extended=True)
        await client.ready()
        tools = await client.tools()
        sid = success(
            await client.call("start_logging", profile_id="local"),
            tools["start_logging"],
        )["session_id"]
        await until(svc, lambda s: s.committed_polls > 0)
        assert await svc.stop_logging(sid) == "failed"
        failed = await wait_status(client, tools, lambda s: s["state"] == "failed")
        assert failed["failure_category"] == "unknown"
        assert failed["rule_status"] == "ready"
        assert failed["archive_status"] == "finalized"
        assert (await svc.get_status()).error_type == "OSError"


async def test_m19_1_isolated_writer_close_failure_is_unknown(tmp_path, monkeypatch):
    close = SQLiteStore.close

    def fail_after_close(store):
        close(store)
        raise sqlite3.OperationalError("writer close failed")

    monkeypatch.setattr(SQLiteStore, "close", fail_after_close)
    async with service(tmp_path / "writer-close.db", rule=READY) as svc:
        client = LocalPeer(svc, extended=True)
        await client.ready()
        tools = await client.tools()
        sid = success(
            await client.call("start_logging", profile_id="local"),
            tools["start_logging"],
        )["session_id"]
        await until(svc, lambda s: s.committed_polls > 0)
        assert await svc.stop_logging(sid) == "failed"
        failed = await wait_status(client, tools, lambda s: s["state"] == "failed")
        assert failed["failure_category"] == "unknown"
        assert failed["rule_status"] == "ready"
        assert failed["archive_status"] == "finalized"
        assert (await svc.get_status()).error_type == "OperationalError"


@pytest.mark.parametrize(
    "stage,expected,rule_expected",
    [
        ("discovery", "discovery", None),
        ("preparation", "unknown", None),
        ("collection", "collection", "ready"),
        ("storage", "storage", "ready"),
    ],
)
async def test_m19_same_exception_type_and_text_give_distinct_categories(
    tmp_path, monkeypatch, stage, expected, rule_expected
):
    message = "identical synthetic failure"

    if stage == "discovery":

        async def fail_discovery(*args, **kwargs):
            raise RuntimeError(message)

        monkeypatch.setattr(_run, "discover", fail_discovery)
    elif stage == "preparation":

        def fail_schedule(self, catalog, now):
            raise RuntimeError(message)

        monkeypatch.setattr(SimulatorProfile, "schedule", fail_schedule)
    elif stage == "collection":

        def fail_poll(self, task, *, sequence):
            raise RuntimeError(message)

        monkeypatch.setattr(DiagnosticReadingExecutor, "execute_record", fail_poll)
    else:

        def fail_storage(*args, **kwargs):
            raise RuntimeError(message)

        monkeypatch.setattr(SQLiteStore, "start_session", fail_storage)

    async with service(tmp_path / f"{stage}.db", rule=READY) as svc:
        client = LocalPeer(svc, extended=True)
        await client.ready()
        tools = await client.tools()
        reply = await client.call("start_logging", profile_id="local")
        if stage == "collection":
            assert not reply["result"]["isError"]
        else:
            assert reply["result"]["isError"]
        failed = await wait_status(client, tools, lambda s: s["state"] == "failed")
        assert failed["rule_status"] == rule_expected
        assert failed["failure_category"] == expected
        assert failed["active_tasks"] is None
        assert (await svc.get_status()).error_type == "RuntimeError"


@pytest.mark.parametrize(
    "stage",
    ["open", "start_session", "append_poll", "append_revision", "finish_session"],
)
async def test_m19_2_primary_storage_failure_stage(
    tmp_path, monkeypatch, servers, stage
):
    path = tmp_path / f"{stage}.db"
    primary = sqlite3.OperationalError(f"{stage} failed")
    if stage == "open":

        def reject_open(self, *args, **kwargs):
            raise primary

        monkeypatch.setattr(SQLiteStore, "__init__", reject_open)
    elif stage == "start_session":

        def reject_start(*args, **kwargs):
            raise primary

        monkeypatch.setattr(SQLiteStore, "start_session", reject_start)
    elif stage == "append_poll":
        original = SQLiteStore.append_poll

        def reject_poll(store, record, **kwargs):
            if record.sequence == 1:
                raise primary
            return original(store, record, **kwargs)

        monkeypatch.setattr(SQLiteStore, "append_poll", reject_poll)
    elif stage == "append_revision":

        def reject_revision(*args, **kwargs):
            raise primary

        monkeypatch.setattr(SQLiteStore, "append_revision", reject_revision)
    else:

        def reject_finish(*args, **kwargs):
            raise primary

        monkeypatch.setattr(SQLiteStore, "finish_session", reject_finish)

    async with service(path, rule=READY) as svc:
        client = LocalPeer(svc, extended=True)
        await client.ready()
        tools = await client.tools()
        start_reply = await client.call("start_logging", profile_id="local")
        if stage in ("open", "start_session"):
            assert start_reply["result"]["isError"]
            failed = await wait_status(client, tools, lambda s: s["state"] == "failed")
            assert failed["rule_status"] == "ready"
            assert failed["failure_category"] == "storage"
            assert failed["archive_status"] is None
            assert failed["committed_revision"] is None
            assert failed["committed_polls"] == "0"
            assert failed["active_tasks"] is None
            assert svc._run.error is primary
            if stage == "open":
                assert not path.exists()
            return

        sid = success(start_reply, tools["start_logging"])["session_id"]
        await until(svc, lambda s: s.committed_polls >= 1)
        if stage == "append_poll":
            failed = await wait_status(client, tools, lambda s: s["state"] == "failed")
            assert failed["failure_category"] == "storage"
            assert failed["archive_status"] == "incomplete"
            assert failed["committed_polls"] == "1"
            assert failed["committed_revision"] == "0"
            assert failed["rule_status"] == "ready"
            assert failed["active_tasks"] is None
            assert svc._run.error is primary
        elif stage == "append_revision":
            accepted = await client.call(
                "configure_logging",
                session_id=sid,
                expected_revision="0",
                overrides=[{"parameter_id": "rpm", "enabled": False}],
            )
            assert success(accepted, tools["configure_logging"])["accepted"]
            failed = await wait_status(client, tools, lambda s: s["state"] == "failed")
            assert failed["failure_category"] == "storage"
            assert failed["archive_status"] == "incomplete"
            assert failed["committed_revision"] == "0"
            assert int(failed["committed_polls"]) >= 1
            assert failed["rule_status"] == "ready"
            assert failed["active_tasks"] is None
            assert svc._run.error is primary
        else:
            stop_reply = await client.call("stop_logging", session_id=sid)
            assert success(stop_reply, tools["stop_logging"]) == {
                "state": "failed",
                "archive_status": "incomplete",
            }
            failed = await wait_status(client, tools, lambda s: s["state"] == "failed")
            assert failed["failure_category"] == "storage"
            assert failed["archive_status"] == "incomplete"
            assert failed["committed_revision"] == "0"
            assert int(failed["committed_polls"]) >= 1
            assert failed["rule_status"] == "ready"
            assert failed["active_tasks"] is None
            assert svc._run.error is primary

        with SQLiteReader(path) as reader:
            record = reader.read_session(sid)
            polls = list(reader.read_polls(sid))
            revisions = list(reader.read_revisions(sid))
        assert record.archive_status == failed["archive_status"]
        assert len(polls) == int(failed["committed_polls"])
        assert [revision.revision for revision in revisions] == [0]
        assert failed["committed_revision"] == "0"


async def test_m19_3_collection_primary_with_storage_secondary(tmp_path, monkeypatch):
    send = SimulatorServer._send_response
    append = SQLiteStore.append_poll
    storage_primary = sqlite3.OperationalError("disk unavailable")

    async def disconnect(server, writer, *args):
        if server.commands.count("010C") == 2:
            writer.close()
            return
        await send(server, writer, *args)

    def reject(store, record, **kwargs):
        if record.sequence == 1:
            raise storage_primary
        return append(store, record, **kwargs)

    monkeypatch.setattr(SimulatorServer, "_send_response", disconnect)
    monkeypatch.setattr(SQLiteStore, "append_poll", reject)
    path = tmp_path / "both.db"
    async with service(path, rule=READY) as svc:
        client = LocalPeer(svc, extended=True)
        await client.ready()
        tools = await client.tools()
        sid = success(
            await client.call("start_logging", profile_id="local"),
            tools["start_logging"],
        )["session_id"]
        failed = await wait_status(client, tools, lambda s: s["state"] == "failed")
        assert failed["failure_category"] == "collection"
        assert failed["rule_status"] == "ready"
        assert failed["archive_status"] == "incomplete"
        assert failed["committed_polls"] == "1"
        assert failed["committed_revision"] == "0"
        assert failed["active_tasks"] is None
        error = svc._run.error
        assert isinstance(error, TransportDisconnected)
        assert error.__cause__ is storage_primary
        with SQLiteReader(path) as reader:
            assert reader.read_session(sid).archive_status == "incomplete"
            assert len(list(reader.read_polls(sid))) == 1


async def test_m19_3_storage_primary_with_finalization_secondary(tmp_path, monkeypatch):
    append = SQLiteStore.append_poll
    storage_primary = sqlite3.OperationalError("disk unavailable")
    finalize_secondary = sqlite3.OperationalError("cannot finalize")

    def reject_append(store, record, **kwargs):
        if record.sequence == 1:
            raise storage_primary
        return append(store, record, **kwargs)

    def reject_mark_incomplete(store, *args, **kwargs):
        raise finalize_secondary

    monkeypatch.setattr(SQLiteStore, "append_poll", reject_append)
    monkeypatch.setattr(SQLiteStore, "mark_incomplete", reject_mark_incomplete)
    path = tmp_path / "primary.db"
    async with service(path, rule=READY) as svc:
        client = LocalPeer(svc, extended=True)
        await client.ready()
        tools = await client.tools()
        sid = success(
            await client.call("start_logging", profile_id="local"),
            tools["start_logging"],
        )["session_id"]
        failed = await wait_status(client, tools, lambda s: s["state"] == "failed")
        assert failed["failure_category"] == "storage"
        assert failed["rule_status"] == "ready"
        assert failed["archive_status"] == "open"
        assert failed["committed_polls"] == "1"
        assert failed["committed_revision"] == "0"
        assert failed["active_tasks"] is None
        error = svc._run.error
        assert error is storage_primary
        assert any(
            "cannot finalize" in note for note in getattr(error, "__notes__", ())
        )
        with SQLiteReader(path) as reader:
            assert reader.read_session(sid).archive_status == "open"
            assert len(list(reader.read_polls(sid))) == 1


async def test_m19_4_rejections_busy_and_normal_lifecycle_keep_null(tmp_path, servers):
    async with service(tmp_path / "lifecycle.db", rule=READY) as svc:
        client = LocalPeer(svc, extended=True)
        await client.ready()
        tools = await client.tools()
        idle = await status_via_mcp(client, tools)
        assert idle["state"] == "idle"
        assert idle["rule_status"] is None
        assert idle["failure_category"] is None

        wrong = await client.call("start_logging", profile_id="other")
        assert error_text(wrong) == "invalid_profile"
        assert await status_via_mcp(client, tools) == idle
        assert not servers and not (tmp_path / "lifecycle.db").exists()

        sid = success(
            await client.call("start_logging", profile_id="local"),
            tools["start_logging"],
        )["session_id"]
        await until(svc, lambda s: s.committed_polls > 0)
        running = await status_via_mcp(client, tools)
        assert running["state"] == "running"
        assert running["rule_status"] == "ready"
        assert running["failure_category"] is None
        assert running["active_tasks"] is not None

        with pytest.raises(RuntimeError, match="busy"):
            await svc.start_logging("local")
        assert await status_via_mcp(client, tools) == running

        async with service(
            tmp_path / "denied.db", rights=frozenset({"read"})
        ) as denied:
            with pytest.raises(PermissionError):
                await denied.start_logging("local")
            denied_client = LocalPeer(denied, extended=True, rights=frozenset({"read"}))
            await denied_client.ready()
            denied_tools = await denied_client.tools()
            denied_status = await status_via_mcp(denied_client, denied_tools)
            assert denied_status["state"] == "idle"
            assert denied_status["rule_status"] is None
            assert denied_status["failure_category"] is None
        assert len(servers) == 1

        stopped_reply = await client.call("stop_logging", session_id=sid)
        assert success(stopped_reply, tools["stop_logging"]) == {
            "state": "stopped",
            "archive_status": "finalized",
        }
        stopped = await status_via_mcp(client, tools)
        assert stopped["state"] == "stopped"
        assert stopped["rule_status"] == "ready"
        assert stopped["failure_category"] is None
        assert stopped["active_tasks"] is None

        second = success(
            await client.call("start_logging", profile_id="local"),
            tools["start_logging"],
        )["session_id"]
        assert second != sid
        fresh = await wait_status(
            client,
            tools,
            lambda s: s["state"] == "running" and s["session_id"] == second,
        )
        assert fresh["rule_status"] == "ready"
        assert fresh["failure_category"] is None
        assert fresh["active_tasks"] is not None
        assert (await svc.get_status()).error_type is None
        await svc.stop_logging(second)


async def test_m19_4_transport_failure_does_not_autoretry_or_leak_slot(
    tmp_path, monkeypatch, servers
):
    send = SimulatorServer._send_response

    async def disconnect(server, writer, *args):
        if server is servers[0] and server.commands.count("010C") == 2:
            writer.close()
            return
        await send(server, writer, *args)

    async with service(tmp_path / "retry.db", rule=READY) as svc:
        client = LocalPeer(svc, extended=True)
        await client.ready()
        tools = await client.tools()
        with monkeypatch.context() as patch:
            patch.setattr(SimulatorServer, "_send_response", disconnect)
            sid = success(
                await client.call("start_logging", profile_id="local"),
                tools["start_logging"],
            )["session_id"]
            failed = await wait_status(client, tools, lambda s: s["state"] == "failed")
        assert failed["failure_category"] == "collection"
        commands = servers[0].commands
        count = len(servers)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert len(servers) == count
        assert servers[0].commands == commands

        second = success(
            await client.call("start_logging", profile_id="local"),
            tools["start_logging"],
        )["session_id"]
        assert second != sid
        assert len(servers) == 2
        fresh = await wait_status(
            client,
            tools,
            lambda s: (
                s["state"] == "running"
                and s["session_id"] == second
                and int(s["committed_polls"]) > 0
            ),
        )
        assert fresh["rule_status"] == "ready"
        assert fresh["failure_category"] is None
        assert fresh["active_tasks"] is not None
        assert (await svc.get_status()).error_type is None
        await svc.stop_logging(second)


async def test_m19_4_cancel_is_not_failure_and_releases_slot(tmp_path, monkeypatch):
    async with service(tmp_path / "cancel.db", rule=READY) as svc:
        client = LocalPeer(svc, extended=True)
        await client.ready()
        tools = await client.tools()
        async with blocked(monkeypatch, "start_session") as (gate, _):
            start = asyncio.create_task(svc.start_logging("local"))
            try:
                await asyncio.wait_for(gate.entered.wait(), 10)
                starting = await status_via_mcp(client, tools)
                assert starting["state"] == "starting"
                assert starting["rule_status"] == "ready"
                assert starting["failure_category"] is None
                start.cancel()
                await asyncio.sleep(0)
                assert not start.done()
            finally:
                gate.release.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(start, 10)
        cancelled = await wait_status(client, tools, lambda s: s["state"] == "stopped")
        assert cancelled["archive_status"] == "finalized"
        assert cancelled["rule_status"] == "ready"
        assert cancelled["failure_category"] is None
        assert cancelled["active_tasks"] is None
        assert (await svc.get_status()).error_type is None

        sid = await svc.start_logging("local")
        fresh = await wait_status(
            client,
            tools,
            lambda s: s["state"] == "running" and s["session_id"] == sid,
        )
        assert fresh["rule_status"] == "ready"
        assert fresh["failure_category"] is None
        await svc.stop_logging(sid)
