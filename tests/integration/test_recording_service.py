"""06.3: direct service calls against the embedded loopback simulator."""

import asyncio
import sqlite3
from contextlib import asynccontextmanager
from dataclasses import replace
from importlib import import_module

import pytest
from test_runtime_polling_configuration_final import PROTOCOLS
from test_scheduler_acceptance import definitions
from test_sqlite_recording_tcp import WorkerGate
from test_telemetry_record_publication_tcp import DISCOVERY_COMMANDS, TIMEOUT

from subaru_mcp.obd.client import ObdClient
from subaru_mcp.registry.model import ParameterRegistry, Protocol
from subaru_mcp.scheduler.configuration import PollingOverride
from subaru_mcp.simulator.server import SimulatorServer
from subaru_mcp.storage.sqlite import SQLiteReader, SQLiteStore
from subaru_mcp.telemetry.capture import ThresholdRule

pytestmark = pytest.mark.asyncio
ALL = frozenset({"read", "control", "configure"})
OFF = (PollingOverride("rpm", enabled=False),)


@pytest.fixture
def servers(monkeypatch):
    seen = []
    start = SimulatorServer.start

    async def observe(server):
        seen.append(server)
        await start(server)

    monkeypatch.setattr(SimulatorServer, "start", observe)
    yield seen
    for server in seen:
        with pytest.raises(RuntimeError, match="not started"):
            _ = server.port


def service(
    path,
    protocol=Protocol.OBD,
    code="6",
    *,
    ids=None,
    registry=None,
    rights=ALL,
    rule=None,
):
    api = import_module("subaru_mcp.recording")
    profile = api.SimulatorProfile(
        "local",
        protocol,
        code,
        registry or definitions(),
        ids if ids is not None else (("rpm",) if protocol is Protocol.OBD else ("c4",)),
        rule=rule,
    )
    return api.RecordingService(path, profile=profile, permissions=rights)


async def until(app, check):
    async with asyncio.timeout(TIMEOUT):
        while not check(status := await app.get_status()):
            await asyncio.sleep(0.005)
        return status


@asynccontextmanager
async def blocked(monkeypatch, method):
    gate = WorkerGate()
    original = getattr(SQLiteStore, method)
    calls = []

    def delayed(store, *args, **kwargs):
        calls.append(method)
        gate.hold()
        return original(store, *args, **kwargs)

    monkeypatch.setattr(SQLiteStore, method, delayed)
    try:
        yield gate, calls
    finally:
        gate.release.set()


@pytest.mark.parametrize("protocol,code", PROTOCOLS)
async def test_a11_start_race(tmp_path, servers, protocol, code):
    path = tmp_path / "race.db"
    async with service(path, protocol, code) as app:
        assert (await app.get_status()).session_id is None
        assert not servers and not path.exists()
        results = await asyncio.gather(
            app.start_logging("local"),
            app.start_logging("local"),
            return_exceptions=True,
        )
        (sid,) = [r for r in results if isinstance(r, str)]
        (error,) = [r for r in results if isinstance(r, Exception)]
        assert error.code == "busy"
        assert len(servers) == 1
        status = await until(app, lambda s: s.committed_polls > 0)
        assert status.session_id == sid and status.committed_revision == 0
        discovery = DISCOVERY_COMMANDS[protocol, code]
        assert servers[0].commands[: len(discovery)] == discovery
        await app.stop_logging(sid)
    with SQLiteReader(path) as reader:
        assert reader.read_session(sid).archive_status == "finalized"


async def test_a11_local_permissions(tmp_path, servers):
    path = tmp_path / "access.db"
    api = import_module("subaru_mcp.recording")
    async with api.RecordingService(path) as default:
        with pytest.raises(PermissionError):
            await default.start_logging("local")
        with pytest.raises(PermissionError):
            await default.get_status()
    async with service(path, rights=frozenset({"read"})) as reader:
        with pytest.raises(PermissionError):
            await reader.start_logging("local")
        with pytest.raises(PermissionError):
            await reader.stop_logging("fake")
        with pytest.raises(PermissionError):
            reader.configure_logging("fake", 0, OFF)
    async with service(path) as app:
        with pytest.raises(ValueError, match="invalid_profile"):
            await app.start_logging("other")
    assert not servers and not path.exists()


async def test_a11_cancel_during_startup_cleanup(tmp_path, servers, monkeypatch):
    closing, release = asyncio.Event(), asyncio.Event()
    close = SimulatorServer.close

    async def fail(client):
        raise RuntimeError("discovery failed")

    async def delayed_close(server):
        closing.set()
        await release.wait()
        await close(server)

    monkeypatch.setattr(ObdClient, "discover_evidence", fail)
    monkeypatch.setattr(SimulatorServer, "close", delayed_close)
    async with service(tmp_path / "cleanup.db") as app:
        start = asyncio.create_task(app.start_logging("local"))
        await asyncio.wait_for(closing.wait(), TIMEOUT)
        try:
            start.cancel()
            await asyncio.sleep(0)
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(start, TIMEOUT)
            with pytest.raises(RuntimeError, match="not started"):
                _ = servers[0].port
            assert (await app.get_status()).error_type == "RuntimeError"
        finally:
            release.set()
            await close(servers[0])


async def test_a11_retry_after_failed_discovery(tmp_path, servers, monkeypatch):
    discover = ObdClient.discover_evidence

    async def once(client):
        if len(servers) == 1:
            raise RuntimeError("discovery failed")
        return await discover(client)

    monkeypatch.setattr(ObdClient, "discover_evidence", once)
    async with service(tmp_path / "retry.db") as app:
        with pytest.raises(RuntimeError, match="discovery failed"):
            await app.start_logging("local")
        previous = await app.get_status()
        assert previous.state == "failed"
        assert await app.start_logging("local") != previous.session_id
        assert len(servers) == 2


async def test_a11_cancel_initial_commit(tmp_path, servers, monkeypatch):
    path = tmp_path / "cancel.db"
    async with (
        service(path) as app,
        blocked(monkeypatch, "start_session") as (gate, calls),
    ):
        task = asyncio.create_task(app.start_logging("local"))
        await asyncio.wait_for(gate.entered.wait(), TIMEOUT)
        starting = await app.get_status()
        assert starting.state == "starting" and starting.committed_revision is None
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        gate.release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert calls == ["start_session"]
        assert servers[0].commands == DISCOVERY_COMMANDS[Protocol.OBD, "6"]
        with SQLiteReader(path) as reader:
            assert (
                reader.read_session(starting.session_id).archive_status == "finalized"
            )
            assert list(reader.read_polls(starting.session_id)) == []


async def test_a11_process_slot_and_separate_rights(tmp_path, servers):
    async with (
        service(tmp_path / "a.db", rights=frozenset({"control"})) as first,
        service(tmp_path / "b.db") as second,
    ):
        sid = await first.start_logging("local")
        with pytest.raises(RuntimeError, match="busy"):
            await second.start_logging("local")
        with pytest.raises(PermissionError):
            first.configure_logging(sid, 0, OFF)
        with pytest.raises(PermissionError):
            first.query_samples(sid)
        with pytest.raises(PermissionError):
            await first.get_status()
        assert len(servers) == 1
        await first.stop_logging(sid)
        assert await second.start_logging("local") != sid


@pytest.mark.parametrize("stage", ["discovery", "initial", "cancel"])
async def test_a11_startup_cleanup(tmp_path, servers, monkeypatch, stage):
    path = tmp_path / "startup.db"
    entered = asyncio.Event()

    async def fail_discovery(client):
        entered.set()
        if stage == "cancel":
            await asyncio.Event().wait()
        raise RuntimeError("discovery failed")

    def fail_initial(*args, **kwargs):
        raise sqlite3.OperationalError("initial failed")

    if stage == "initial":
        monkeypatch.setattr(SQLiteStore, "start_session", fail_initial)
    else:
        monkeypatch.setattr(ObdClient, "discover_evidence", fail_discovery)
    async with service(path) as app:
        task = asyncio.create_task(app.start_logging("local"))
        if stage == "cancel":
            await asyncio.wait_for(entered.wait(), TIMEOUT)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            with pytest.raises(
                (RuntimeError, sqlite3.OperationalError), match=stage + " failed"
            ):
                await task
        assert len(servers) == 1
        with pytest.raises(RuntimeError):
            _ = servers[0].port
        assert (await app.get_status()).committed_revision is None
        if stage == "initial":
            path.rename(tmp_path / "closed.db")
        else:
            assert not path.exists()


async def test_a12_disable_noop_wake(tmp_path, servers):
    path = tmp_path / "wake.db"
    async with service(path) as app:
        sid = await app.start_logging("local")
        await until(app, lambda s: s.committed_polls > 0)
        assert app.configure_logging(sid, 0, OFF).accepted
        idle = await until(app, lambda s: s.committed_revision == 1)
        assert idle.revision == 1 and not idle.pending
        before = servers[0].commands
        app.configure_logging(sid, 1, OFF)
        assert (await until(app, lambda s: not s.pending)).revision == 1
        assert servers[0].commands == before
        app.configure_logging(
            sid, 1, (PollingOverride("rpm", enabled=True, target_hz=20),)
        )
        await until(app, lambda s: s.committed_polls > idle.committed_polls)
        await app.stop_logging(sid)
    with SQLiteReader(path) as reader:
        first, empty, last = reader.read_revisions(sid)
        assert first.revision == 0 and empty.tasks == ()
        assert (
            empty.effective_from_sequence
            == last.effective_from_sequence
            == idle.committed_polls
        )
        assert last.tasks[0].interval_ns == 50_000_000
        polls = list(reader.read_polls(sid))
        assert [p.revision for p in polls[: idle.committed_polls]] == [
            0
        ] * idle.committed_polls
        assert polls[-1].revision == 2


@pytest.mark.parametrize("during", [False, True])
async def test_a12_stop_boundary(tmp_path, servers, monkeypatch, during):
    path = tmp_path / "boundary.db"
    method = "append_revision" if during else "append_poll"
    async with service(path) as app, blocked(monkeypatch, method) as (gate, calls):
        sid = await app.start_logging("local")
        if during:
            app.configure_logging(sid, 0, OFF)
        await asyncio.wait_for(gate.entered.wait(), TIMEOUT)
        if not during:
            app.configure_logging(sid, 0, OFF)
        status = await app.get_status()
        assert status.revision == int(during) and status.pending is not during
        assert status.committed_revision == 0
        stop = asyncio.create_task(app.stop_logging(sid))
        await asyncio.sleep(0)
        assert not stop.done()
        gate.release.set()
        await stop
        final = await app.get_status()
        assert not final.pending and final.committed_revision == int(during)
        assert calls == [method]
    with SQLiteReader(path) as reader:
        assert len(list(reader.read_revisions(sid))) == 1 + int(during)


@pytest.mark.parametrize(
    "case",
    [
        "revision",
        "bool",
        "duplicate",
        "unknown",
        "slow",
        "fast",
        "sum",
        "count",
        "busy",
        "session",
        "type",
        "batch",
    ],
)
async def test_a13_atomic_rejection(tmp_path, servers, monkeypatch, case):
    path = tmp_path / "reject.db"
    extra = tuple(
        replace(definitions().get("rpm"), id=f"p{i}", target_hz=0.1) for i in range(33)
    )
    registry = ParameterRegistry((*definitions().definitions(), *extra))
    async with (
        service(path, ids=tuple(p.id for p in extra[:32]), registry=registry) as app,
        blocked(monkeypatch, "append_poll") as (gate, _),
    ):
        sid = await app.start_logging("local")
        await asyncio.wait_for(gate.entered.wait(), TIMEOUT)
        change = PollingOverride("p0", target_hz=1)
        if case == "busy":
            app.configure_logging(sid, 0, (change,))
        before = await app.get_status()
        history = servers[0].commands
        overrides = {
            "duplicate": (change, change),
            "unknown": (change, PollingOverride("unknown", enabled=True)),
            "slow": (PollingOverride("p0", target_hz=0.09),),
            "fast": (PollingOverride("p0", target_hz=21),),
            "sum": tuple(PollingOverride(f"p{i}", target_hz=20) for i in range(3)),
            "count": (PollingOverride("p32", enabled=True),),
            "type": (change, object()),
            "batch": tuple(PollingOverride(p.id, enabled=False) for p in extra),
        }.get(case, (change,))
        revision = {"revision": 1, "bool": False}.get(case, 0)
        with pytest.raises((ValueError, RuntimeError)):
            app.configure_logging(
                "other" if case == "session" else sid, revision, overrides
            )
        assert await app.get_status() == before
        assert servers[0].commands == history
        stop = asyncio.create_task(app.stop_logging(sid))
        await asyncio.sleep(0)
        gate.release.set()
        await stop
    with SQLiteReader(path) as reader:
        assert len(list(reader.read_revisions(sid))) == 1
        assert len(list(reader.read_polls(sid))) == 1


@pytest.mark.parametrize("count,hz", [(33, 1), (3, 20), (1, 21), (1, 0.01)])
async def test_a13_start_limits(tmp_path, servers, count, hz):
    path = tmp_path / "limits.db"
    params = tuple(
        replace(definitions().get("rpm"), id=f"p{i}", target_hz=hz)
        for i in range(count)
    )
    async with service(
        path, ids=tuple(p.id for p in params), registry=ParameterRegistry(params)
    ) as app:
        with pytest.raises(ValueError, match="limit_exceeded"):
            await app.start_logging("local")
        assert not path.exists()
        assert all(
            server.commands == DISCOVERY_COMMANDS[Protocol.OBD, "6"]
            for server in servers
        )


async def test_a14_restart_read_cancel_and_stop(tmp_path, servers):
    path = tmp_path / "restart.db"
    async with service(path) as app:
        first = await app.start_logging("local")
        assert await app.stop_logging(first) == await app.stop_logging(first)
        second = await app.start_logging("local")
        assert second != first and len(servers) == 2
        with pytest.raises(ValueError, match="wrong_session"):
            await app.stop_logging(first)
        query = asyncio.create_task(app.get_status())
        query.cancel()
        with pytest.raises(asyncio.CancelledError):
            await query
        with pytest.raises(RuntimeError, match="archive_unavailable"):
            app.query_samples(second)
        status = await until(app, lambda s: s.committed_polls > 0)
        assert status.session_id == second and status.state == "running"
        await app.stop_logging(second)
        assert app.query_samples(second).items[0].sequence == 0
        assert app.get_stats(second, 0, 0).items["rpm"].attempts == 1
        assert app.get_events(second).items == ()


@pytest.mark.parametrize("stage", ["poll", "sql"])
async def test_a14_eof_waits_for_inflight(tmp_path, servers, monkeypatch, stage):
    path = tmp_path / "eof.db"
    entered, release = asyncio.Event(), asyncio.Event()
    send = SimulatorServer._send_response

    async def hold(server, *args):
        if server.commands[-1] == "010C":
            entered.set()
            await release.wait()
        await send(server, *args)

    if stage == "poll":
        monkeypatch.setattr(SimulatorServer, "_send_response", hold)
    async with (
        service(path, rule=ThresholdRule("rpm", "rpm", 1)) as app,
        blocked(monkeypatch, "append_poll") as (gate, calls),
    ):
        sid = await app.start_logging("local")
        if stage == "poll":
            await asyncio.wait_for(entered.wait(), TIMEOUT)
        else:
            await asyncio.wait_for(gate.entered.wait(), TIMEOUT)
        shutdown = asyncio.create_task(app.aclose())
        await asyncio.sleep(0)
        assert not shutdown.done()
        release.set()
        gate.release.set()
        await asyncio.wait_for(shutdown, TIMEOUT)
        assert calls == ["append_poll"]
        assert servers[0].commands.count("010C") == 1
        with SQLiteReader(path) as reader:
            assert reader.read_session(sid).archive_status == "finalized"
            (event,) = reader.read_events(sid)
            assert event.close_reason == "session_ended"


async def test_a15_initial_failure_survives_cleanup_error(
    tmp_path, servers, monkeypatch
):
    close = SimulatorServer.close
    primary = sqlite3.OperationalError("initial transaction failed")

    def reject(*args, **kwargs):
        raise primary

    async def fail_after_close(server):
        await close(server)
        raise OSError("secondary cleanup failure")

    monkeypatch.setattr(SQLiteStore, "start_session", reject)
    monkeypatch.setattr(SimulatorServer, "close", fail_after_close)
    async with service(tmp_path / "initial.db") as app:
        with pytest.raises(sqlite3.OperationalError) as caught:
            await app.start_logging("local")
        assert caught.value is primary
        assert any("secondary cleanup failure" in note for note in primary.__notes__)
        status = await app.get_status()
        assert status.error_type == "OperationalError"
        assert status.archive_status is None and status.committed_revision is None


@pytest.mark.parametrize("failure", ["disconnect", "sqlite", "both"])
async def test_a15_failure_prefix(tmp_path, servers, monkeypatch, failure):
    path = tmp_path / "failure.db"
    send = SimulatorServer._send_response
    append = SQLiteStore.append_poll

    async def disconnect(server, writer, *args):
        if failure != "sqlite" and server.commands.count("010C") == 2:
            writer.close()
            return
        await send(server, writer, *args)

    def reject(store, record, **kwargs):
        if failure != "disconnect" and record.sequence == 1:
            raise sqlite3.OperationalError("disk unavailable")
        append(store, record, **kwargs)

    monkeypatch.setattr(SimulatorServer, "_send_response", disconnect)
    monkeypatch.setattr(SQLiteStore, "append_poll", reject)
    async with service(path) as app:
        sid = await app.start_logging("local")
        status = await until(app, lambda s: s.state == "failed")
        assert status.error_type == (
            "OperationalError" if failure == "sqlite" else "TransportDisconnected"
        )
        assert status.committed_polls == (2 if failure == "disconnect" else 1)
        assert status.archive_status == (
            "finalized" if failure == "disconnect" else "incomplete"
        )
        await app.stop_logging(sid)
        assert len(servers) == 1 and servers[0].commands.count("010C") == 2
        with SQLiteReader(path) as reader:
            assert reader.read_session(sid).archive_status == status.archive_status
            assert len(list(reader.read_polls(sid))) == status.committed_polls
        assert await app.start_logging("local") != sid
        assert len(servers) == 2
