"""CIQ-01..10: collector-level acceptance on real loopback TCP (05.6.8)."""

import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

import pytest
from ssm_policy_fixtures_tcp import simulator_policy
from test_capability_acceptance import PartialElm
from test_capability_acceptance import registry as capability_registry
from test_capability_acceptance_qa import NegativeElm
from test_runtime_polling_configuration_final import PROTOCOLS, ObservedWaiter
from test_runtime_polling_configuration_tcp import registry as runtime_registry
from test_scheduler_acceptance import definitions as scheduler_registry
from test_telemetry_record_publication_tcp import DISCOVERY_COMMANDS

from subaru_mcp.collector.executor import DiagnosticReadingExecutor
from subaru_mcp.collector.loop import TelemetryCollectionLoop
from subaru_mcp.collector.model import SessionConfig, SessionState
from subaru_mcp.collector.owner import DiagnosticSessionOwner
from subaru_mcp.elm.driver import ElmDriver
from subaru_mcp.obd.client import ObdClient
from subaru_mcp.registry.capability import CapabilityStatus
from subaru_mcp.registry.model import ParameterRegistry, Priority, Protocol
from subaru_mcp.registry.resolved_catalog import (
    ResolvedParameterCatalog,
    resolve_registry,
)
from subaru_mcp.scheduler.configuration import PollingOverride
from subaru_mcp.scheduler.model import build_schedule
from subaru_mcp.scheduler.overload import AgingPolicy
from subaru_mcp.simulator.diagnostic import DiagnosticScenario
from subaru_mcp.simulator.elm import VirtualElm
from subaru_mcp.simulator.server import SimulatorServer
from subaru_mcp.ssm.client import SsmClient
from subaru_mcp.ssm.factory import create_ssm_transport
from subaru_mcp.telemetry.clock import ManualClock
from subaru_mcp.telemetry.model import TelemetrySample
from subaru_mcp.telemetry.quality import DataQuality, TelemetryRecord, quality_of
from subaru_mcp.transport.tcp import TcpTransport

MS = 1_000_000
TIMEOUT = 5
STAMP = datetime(2026, 1, 1, tzinfo=UTC)
CORRECTED = datetime(2025, 1, 1, tzinfo=UTC)


class ObservedClockWaiter:
    """Advance only virtual time; the idle acceptance uses the real waiter."""

    def __init__(self):
        self.deadlines = []

    async def wait(self, *, deadline_ns, clock, wake_event):
        self.deadlines.append(deadline_ns)
        if deadline_ns is None:
            await wake_event.wait()
        elif not wake_event.is_set():
            clock.advance_ns(max(0, deadline_ns - clock.monotonic_ns()))


@dataclass
class DiagnosticSession:
    owner: DiagnosticSessionOwner
    loop: TelemetryCollectionLoop
    executor: DiagnosticReadingExecutor
    config: SessionConfig
    clock: ManualClock
    catalog: ResolvedParameterCatalog
    server: SimulatorServer
    wire: TcpTransport
    adapter: VirtualElm
    before: tuple[str, ...]
    writes: list[tuple[str, int, tuple[int, ...]]]
    completed: list[int]
    init_states: list[SessionState]
    initialized_states: list[SessionState]
    close_states: list[SessionState]
    closed_states: list[SessionState]
    cleanup_tasks: list[asyncio.Task]
    starting: asyncio.Event
    closing: asyncio.Event

    def assert_history(self, polling: tuple[str, ...]) -> None:
        expected = (*self.before, *polling)
        assert self.server.commands == expected
        assert tuple(command for command, _, _ in self.writes) == expected

    def assert_finished(self, polling: tuple[str, ...], *, count: int, revision: int):
        self.assert_history(polling)
        snapshot = self.owner.snapshot()
        assert snapshot.state is SessionState.STOPPED
        assert snapshot.started_at == STAMP
        assert snapshot.finished_at == self.clock.utc_now()
        assert snapshot.failure_reason is None
        assert self.close_states == self.closed_states == [SessionState.STOPPING]
        assert len(self.cleanup_tasks) == 1 and self.cleanup_tasks[0].done()
        assert not self.wire.connected
        assert self.loop.next_sequence == count
        configuration = self.owner.configuration_snapshot()
        assert configuration.revision == revision
        assert not configuration.pending
        with pytest.raises(RuntimeError):
            self.owner.request_reconfiguration(())


@asynccontextmanager
async def diagnostic_session(
    protocol,
    code,
    *,
    initial_ids=None,
    registry=None,
    adapter=None,
    scenario_name="p0304_hot_load",
    session_id="collector-final",
    aging_policy=None,
    waiter=None,
    init_release=None,
    close_release=None,
    discovery=None,
):
    """Reuse actual discovery and explicit resource transfer, not a new factory."""
    if adapter is None:
        scenario = DiagnosticScenario(scenario_name, protocol=code)
        scenario.advance(70)
        adapter = scenario.adapter
    if registry is None:
        registry = runtime_registry(protocol)
    server = SimulatorServer(adapter)
    async with AsyncExitStack() as cleanup:
        # Backstop cleanup also covers failures before ownership is transferred.
        cleanup.push_async_callback(server.close)
        await server.start()
        wire = TcpTransport("127.0.0.1", server.port, timeout=10)
        cleanup.push_async_callback(wire.close)
        driver = ElmDriver(wire, timeout=10)
        clock = ManualClock(utc_start=STAMP)
        ssm = None
        writes = []
        completed = []
        init_states, initialized_states, close_states, closed_states = [], [], [], []
        cleanup_tasks = []
        starting, closing = asyncio.Event(), asyncio.Event()
        original_write = wire.write

        async def observe_write(data):
            assert data.endswith(b"\r")
            writes.append(
                (data[:-1].decode("ascii"), clock.monotonic_ns(), tuple(completed))
            )
            await original_write(data)

        wire.write = observe_write
        await wire.connect()
        if protocol is Protocol.OBD:
            for command in ("ATE0", "ATL0", "ATS0"):
                await driver.command(command)
            obd = ObdClient(driver)
            catalog = resolve_registry(
                registry, obd_evidence=await obd.discover_evidence()
            )
            kwargs = {"obd_client": obd}
        else:
            ssm = SsmClient(
                create_ssm_transport(
                    driver, {"code": code}, policy=simulator_policy(registry)
                )
            )
            cleanup.push_async_callback(ssm.close)
            catalog = resolve_registry(registry, ssm_identity=await ssm.initialize())
            kwargs = {"ssm_client": ssm}
        before = DISCOVERY_COMMANDS[protocol, code] if discovery is None else discovery
        assert server.commands == before
        assert tuple(command for command, _, _ in writes) == before
        config = SessionConfig(
            session_id,
            protocol,
            AgingPolicy() if aging_policy is None else aging_policy,
        )
        executor = DiagnosticReadingExecutor(config, clock, **kwargs)
        tasks = build_schedule(catalog, protocol=protocol, start_ns=0)
        if initial_ids is not None:
            selected = {task.parameter.definition.id: task for task in tasks}
            tasks = tuple(selected[name] for name in initial_ids)
        loop = TelemetryCollectionLoop(
            config, clock, executor, tasks, catalog=catalog, waiter=waiter
        )

        async def initialize():
            init_states.append(owner.snapshot().state)
            assert wire.connected
            starting.set()
            if init_release is not None:
                await init_release.wait()
            initialized_states.append(owner.snapshot().state)

        async def close():
            cleanup_task = asyncio.current_task()
            assert cleanup_task is not None
            cleanup_tasks.append(cleanup_task)
            close_states.append(owner.snapshot().state)
            closing.set()
            if close_release is not None:
                await close_release.wait()
            try:
                if ssm is not None:
                    await ssm.close()
            finally:
                await wire.close()
            assert not wire.connected
            closed_states.append(owner.snapshot().state)

        owner = DiagnosticSessionOwner(
            config,
            clock,
            loop,
            initialize=initialize,
            close=close,
            session_valid=lambda: wire.connected,
        )
        yield DiagnosticSession(
            owner,
            loop,
            executor,
            config,
            clock,
            catalog,
            server,
            wire,
            adapter,
            before,
            writes,
            completed,
            init_states,
            initialized_states,
            close_states,
            closed_states,
            cleanup_tasks,
            starting,
            closing,
        )


async def cancel_and_join(task):
    if not task.done():
        task.cancel()
    await asyncio.gather(task, return_exceptions=True)


def command_table(protocol, code):
    if protocol is Protocol.OBD:
        return {"rpm": "010C", "load": "0104", "coolant": "0105", "baro": "0133"}
    prefix = "" if code == "6" else "05"
    return {
        "c4": prefix + "A8000000D9",
        "c3": prefix + "A8000000D8",
        "c2": prefix + "A8000000CF",
        "roughness_4": prefix + "A8000000D9",
        "roughness_3": prefix + "A8000000D8",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol,code", PROTOCOLS)
async def test_it01_multitask_overload_recovery_and_live_configuration(
    protocol, code, monkeypatch
):
    ids = ("rpm", "load", "coolant") if protocol is Protocol.OBD else ("c4", "c3", "c2")
    a, b, c = ids
    original = scheduler_registry()
    registry = ParameterRegistry(
        replace(original.get(name), priority=priority, target_hz=hz)
        for name, priority, hz in zip(
            ids,
            (Priority.CRITICAL, Priority.HIGH, Priority.LOW),
            (10, 5, 1),
            strict=True,
        )
    )
    commands = command_table(protocol, code)
    expected_ids = (a, b, c, b, a, a, b)
    expected_commands = tuple(commands[name] for name in expected_ids)
    expected_starts = (0, 150, 300, 500, 550, 600, 610)
    expected_ends = (150, 300, 450, 510, 560, 610, 620)
    expected_durations = (150, 150, 150, 10, 10, 10, 10)
    expected_deadlines = (200, 400, 1000, 600, 600, 650, 800)
    waiter = ObservedClockWaiter()
    entered, release = asyncio.Event(), asyncio.Event()
    async with diagnostic_session(
        protocol,
        code,
        registry=registry,
        aging_policy=AgingPolicy(low_ns=250 * MS),
        waiter=waiter,
    ) as s:
        records: list[TelemetryRecord] = []
        snapshots = []
        before_publication_returns = []
        measured = []
        original_exchange = s.adapter.exchange

        def timed_exchange(command):
            response = original_exchange(command)
            if command in commands.values():
                index = len(measured)
                measured.append(command)
                s.clock.advance_ns(expected_durations[index] * MS)
            return response

        monkeypatch.setattr(s.adapter, "exchange", timed_exchange)

        async def consume(record):
            records.append(record)
            snapshots.append(s.owner.configuration_snapshot())
            if record.sequence == 2:
                entered.set()
                await release.wait()
                before_publication_returns.append(s.owner.configuration_snapshot())
            if record.sequence == 6:
                s.owner.request_stop()
            s.completed.append(record.sequence)

        running = asyncio.create_task(s.owner.run(consume))
        try:
            await asyncio.wait_for(entered.wait(), TIMEOUT)
            s.assert_history(expected_commands[:3])
            assert tuple(r.parameter_id for r in records) == ids
            assert s.completed == [0, 1]
            assert s.loop.next_sequence == 3
            before = s.owner.configuration_snapshot()
            assert tuple(t.next_due_ns for t in before.tasks) == (
                200 * MS,
                400 * MS,
                1000 * MS,
            )
            s.owner.request_reconfiguration(
                (
                    PollingOverride(a, target_hz=20),
                    PollingOverride(b, priority=Priority.CRITICAL),
                )
            )
            s.clock.advance_ns(50 * MS)
            s.clock.set_utc(CORRECTED)
            pending = s.owner.configuration_snapshot()
            assert (
                pending.pending
                and pending.revision == 0
                and pending.tasks is before.tasks
            )
            assert s.owner.snapshot().state is SessionState.RUNNING
            s.assert_history(expected_commands[:3])
            release.set()
            await asyncio.wait_for(running, TIMEOUT)
        finally:
            release.set()
            await cancel_and_join(running)
        assert before_publication_returns == [pending], (
            "Configuration changed before the publication callback returned"
        )
        assert all(isinstance(record, TelemetrySample) for record in records)
        assert tuple(r.parameter_id for r in records) == expected_ids
        assert [r.sequence for r in records] == list(range(7)) == s.completed
        assert all(
            r.session_id == s.config.session_id and r.protocol is protocol
            for r in records
        )
        assert [r.monotonic_ns for r in records] == [n * MS for n in expected_ends]
        assert [r.latency_ns for r in records] == [n * MS for n in expected_durations]
        assert [r.timestamp_utc for r in records] == [
            *(STAMP + timedelta(milliseconds=n) for n in expected_ends[:3]),
            *(CORRECTED + timedelta(milliseconds=n - 500) for n in expected_ends[3:]),
        ]
        assert all(quality_of(r) is DataQuality.GOOD for r in records)
        evidence = (
            {
                a: (3500, "rpm", ("410C36B0",)),
                b: (217 * 100 / 255, "%", ("4104D9",)),
                c: (93, "C", ("410585",)),
            }
            if protocol is Protocol.OBD
            else {
                a: (17, "count", b"\xe8\x11"),
                b: (0, "count", b"\xe8\x00"),
                c: (0, "count", b"\xe8\x00"),
            }
        )
        for index, (record, snapshot) in enumerate(
            zip(records, snapshots, strict=True)
        ):
            value, unit, raw = evidence[record.parameter_id]
            assert record.value == pytest.approx(value)
            assert (record.unit, record.raw) == (unit, raw)
            active = next(
                t
                for t in snapshot.tasks
                if t.parameter.definition.id == record.parameter_id
            )
            assert active.next_due_ns == expected_deadlines[index] * MS
            assert snapshot.revision == int(index >= 3) and not snapshot.pending
        first_after_change = snapshots[3]
        assert tuple(t.next_due_ns for t in first_after_change.tasks) == (
            550 * MS,
            600 * MS,
            1000 * MS,
        )
        assert first_after_change.tasks[0].interval_ns == 50 * MS
        assert (
            first_after_change.tasks[1].parameter.definition.priority
            is Priority.CRITICAL
        )
        assert waiter.deadlines == [550 * MS, 600 * MS]
        assert s.writes[len(s.before) :] == [
            (command, start * MS, tuple(range(index)))
            for index, (command, start) in enumerate(
                zip(expected_commands, expected_starts, strict=True)
            )
        ]
        assert tuple(measured) == expected_commands
        assert tuple(t.next_due_ns for t in s.loop.schedule()) == (
            650 * MS,
            800 * MS,
            1000 * MS,
        )
        assert (
            registry.get(a).target_hz == 10
            and registry.get(b).priority is Priority.HIGH
        )
        s.assert_finished(expected_commands, count=7, revision=1)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "protocol,code,status",
    [
        pytest.param(
            Protocol.OBD, "6", CapabilityStatus.UNSUPPORTED, id="obd-negative"
        ),
        pytest.param(Protocol.OBD, "6", CapabilityStatus.UNKNOWN, id="obd-partial"),
        pytest.param(Protocol.SSM, "6", CapabilityStatus.UNSUPPORTED, id="ssm-can"),
        pytest.param(Protocol.SSM, "3", CapabilityStatus.UNSUPPORTED, id="ssm-kline"),
    ],
)
async def test_it02_new_session_uses_fresh_capability_evidence(protocol, code, status):
    if protocol is Protocol.OBD:
        registry = capability_registry()
        target, available = "baro", "rpm"
        payloads = {12: b"\x0c\x80", 51: b"\x64"}
        first_adapter = VirtualElm(
            DiagnosticScenario("healthy").ecu, protocol=code, obd=payloads
        )
        adapter_class = (
            NegativeElm if status is CapabilityStatus.UNSUPPORTED else PartialElm
        )
        second_adapter = adapter_class(
            DiagnosticScenario("healthy").ecu, protocol=code, obd=payloads
        )
        discovery = (*DISCOVERY_COMMANDS[protocol, code], "0120")
    else:
        registry = scheduler_registry()
        target, available = "c4", "c3"
        first_adapter, second_adapter, discovery = None, None, None
    commands = command_table(protocol, code)
    async with diagnostic_session(
        protocol,
        code,
        initial_ids=(target,),
        registry=registry,
        adapter=first_adapter,
        session_id="first",
        discovery=discovery,
        scenario_name="healthy",
    ) as first:
        assert first.catalog.get(target).status is CapabilityStatus.SUPPORTED
        stale_task = first.loop.schedule()[0]
        first_records = []

        async def consume_first(record):
            first_records.append(record)
            if record.sequence == 0:
                first.owner.request_reconfiguration(
                    (PollingOverride(target, priority=Priority.LOW),)
                )
                first.clock.advance_ns(10_000 * MS)
            else:
                first.owner.request_stop()

        await asyncio.wait_for(first.owner.run(consume_first), TIMEOUT)
        first.assert_finished((commands[target],) * 2, count=2, revision=1)
        assert [r.sequence for r in first_records] == [0, 1]
        assert all(r.session_id == "first" for r in first_records)
        assert all(isinstance(r, TelemetrySample) for r in first_records)
        with pytest.raises(RuntimeError):
            await first.owner.run(consume_first)
        first_snapshot = first.owner.snapshot()
        first_configuration = first.owner.configuration_snapshot()

    async with diagnostic_session(
        protocol,
        code,
        initial_ids=(available,),
        registry=registry,
        adapter=second_adapter,
        session_id="second",
        discovery=discovery,
        scenario_name="unsupported_parameter",
    ) as second:
        assert second.catalog.get(target).status is status
        assert second.catalog.get(available).status is CapabilityStatus.SUPPORTED
        assert (
            second.owner.configuration_snapshot().revision
            == second.loop.next_sequence
            == 0
        )
        with pytest.raises(ValueError):
            TelemetryCollectionLoop(
                second.config,
                second.clock,
                second.executor,
                (stale_task,),
                catalog=second.catalog,
            )
        second.assert_history(())
        second_records, rejected = [], []

        async def consume_second(record):
            second_records.append(record)
            snapshot = second.owner.configuration_snapshot()
            with pytest.raises(ValueError):
                second.owner.request_reconfiguration(
                    (
                        PollingOverride(available, enabled=False),
                        PollingOverride(target, enabled=True),
                    )
                )
            assert second.owner.configuration_snapshot() == snapshot
            rejected.append(True)
            second.owner.request_stop()

        await asyncio.wait_for(second.owner.run(consume_second), TIMEOUT)
        assert rejected == [True]
        assert len(second_records) == 1 and isinstance(
            second_records[0], TelemetrySample
        )
        assert (
            second_records[0].session_id,
            second_records[0].sequence,
            second_records[0].parameter_id,
        ) == ("second", 0, available)
        second.assert_finished((commands[available],), count=1, revision=0)
        assert first.owner.snapshot() is first_snapshot
        assert first.owner.configuration_snapshot() == first_configuration
        assert first.catalog.get(target).status is CapabilityStatus.SUPPORTED


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol,code", PROTOCOLS)
@pytest.mark.parametrize("mode", ["pre-stop", "starting-stop", "starting-cancel"])
async def test_it03_early_session_exit_closes_transferred_resources(
    protocol, code, mode
):
    init_release, close_release = asyncio.Event(), asyncio.Event()
    async with diagnostic_session(
        protocol, code, init_release=init_release, close_release=close_release
    ) as s:
        records = []

        async def consume(record):
            records.append(record)

        async def assert_concurrent_run_rejected():
            duplicate = asyncio.create_task(s.owner.run(consume))
            try:
                done, _ = await asyncio.wait((duplicate,), timeout=TIMEOUT)
                assert duplicate in done, "Repeated run waited for a lifecycle gate"
                with pytest.raises(RuntimeError):
                    duplicate.result()
            finally:
                if not duplicate.done():
                    init_release.set()
                    close_release.set()
                await cancel_and_join(duplicate)

        created = s.owner.snapshot()
        assert created.state is SessionState.CREATED and created.started_at is None
        with pytest.raises(RuntimeError):
            s.owner.request_reconfiguration(())
        if mode == "pre-stop":
            s.owner.request_stop()
            s.owner.request_stop()
        running = asyncio.create_task(s.owner.run(consume))
        try:
            if mode != "pre-stop":
                await asyncio.wait_for(s.starting.wait(), TIMEOUT)
                assert s.owner.snapshot().state is SessionState.STARTING
                assert s.owner.snapshot().started_at == STAMP
                with pytest.raises(RuntimeError):
                    s.owner.request_reconfiguration(())
                await assert_concurrent_run_rejected()
                s.assert_history(())
                if mode == "starting-cancel":
                    running.cancel()
                else:
                    s.owner.request_stop()
                    assert not s.closing.is_set()
                    init_release.set()
            await asyncio.wait_for(s.closing.wait(), TIMEOUT)
            assert s.owner.snapshot().state is SessionState.STOPPING
            assert s.owner.snapshot().finished_at is None
            assert s.wire.connected and not running.done()
            with pytest.raises(RuntimeError):
                s.owner.request_reconfiguration(())
            await assert_concurrent_run_rejected()
            s.assert_history(())
            close_release.set()
            if mode == "starting-cancel":
                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(running, TIMEOUT)
            else:
                await asyncio.wait_for(running, TIMEOUT)
        finally:
            init_release.set()
            close_release.set()
            await cancel_and_join(running)
        assert s.init_states == ([] if mode == "pre-stop" else [SessionState.STARTING])
        assert s.initialized_states == (
            [SessionState.STARTING] if mode == "starting-stop" else []
        )
        assert records == [] and created.state is SessionState.CREATED
        s.assert_finished((), count=0, revision=0)
        with pytest.raises(RuntimeError):
            await s.owner.run(consume)


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol,code", PROTOCOLS)
@pytest.mark.parametrize("empty", [True, False], ids=["empty-stop", "future-cancel"])
async def test_it04_exit_during_real_wait(protocol, code, empty, monkeypatch):
    name = "rpm" if protocol is Protocol.OBD else "roughness_4"
    registry = ParameterRegistry(
        (replace(runtime_registry(protocol).get(name), target_hz=1 / 64),)
    )
    waiter = ObservedWaiter()
    wait = waiter.wait
    wait_returned = asyncio.Event()

    async def observe_wait(*, deadline_ns, clock, wake_event):
        await wait(deadline_ns=deadline_ns, clock=clock, wake_event=wake_event)
        wait_returned.set()

    monkeypatch.setattr(waiter, "wait", observe_wait)
    async with diagnostic_session(
        protocol,
        code,
        initial_ids=() if empty else (name,),
        registry=registry,
        waiter=waiter,
    ) as s:
        records = []

        async def consume(record):
            records.append(record)

        running = asyncio.create_task(s.owner.run(consume))
        expected = () if empty else (command_table(protocol, code)[name],)
        try:
            deadline = await asyncio.wait_for(waiter.deadlines.get(), TIMEOUT)
            assert deadline == (None if empty else 64_000 * MS)
            assert not wait_returned.is_set(), "Waiter returned before stop or cancel"
            assert s.owner.snapshot().state is SessionState.RUNNING
            assert not running.done() and s.wire.connected
            s.assert_history(expected)
            if empty:
                s.owner.request_stop()
                await asyncio.wait_for(running, TIMEOUT)
            else:
                running.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(running, TIMEOUT)
        finally:
            await cancel_and_join(running)
        assert len(records) == int(not empty)
        assert all(isinstance(r, TelemetrySample) for r in records)
        assert s.init_states == [SessionState.STARTING]
        assert waiter.deadlines.empty()
        assert wait_returned.is_set() == empty
        s.assert_finished(expected, count=len(records), revision=0)


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol,code", PROTOCOLS)
async def test_it05_graceful_stop_during_active_read(protocol, code, monkeypatch):
    ids = (
        ("rpm", "coolant")
        if protocol is Protocol.OBD
        else ("roughness_4", "roughness_3")
    )
    command = command_table(protocol, code)[ids[0]]
    response_entered, response_release = asyncio.Event(), asyncio.Event()
    async with diagnostic_session(protocol, code, initial_ids=ids) as s:
        original_send = s.server._send_response

        async def gate_response(writer, response, fault):
            response_entered.set()
            await response_release.wait()
            await original_send(writer, response, fault)

        monkeypatch.setattr(s.server, "_send_response", gate_response)
        records = []

        async def consume(record):
            records.append(record)
            s.completed.append(record.sequence)

        running = asyncio.create_task(s.owner.run(consume))
        try:
            await asyncio.wait_for(response_entered.wait(), TIMEOUT)
            s.assert_history((command,))
            assert not records and s.loop.next_sequence == 0
            before = s.owner.configuration_snapshot()
            assert all(t.next_due_ns == 0 for t in before.tasks)
            s.owner.request_reconfiguration((PollingOverride(ids[0], enabled=False),))
            s.owner.request_stop()
            pending = s.owner.configuration_snapshot()
            assert (
                pending.pending
                and pending.revision == 0
                and pending.tasks is before.tasks
            )
            assert s.owner.snapshot().state is SessionState.RUNNING
            assert not running.done() and not s.closing.is_set() and s.wire.connected
            with pytest.raises(RuntimeError):
                s.owner.request_reconfiguration(())
            response_release.set()
            await asyncio.wait_for(running, TIMEOUT)
        finally:
            response_release.set()
            await cancel_and_join(running)
        assert len(records) == 1 and isinstance(records[0], TelemetrySample)
        assert (records[0].sequence, records[0].parameter_id) == (0, ids[0])
        assert s.completed == [0]
        assert tuple(t.parameter.definition.id for t in s.loop.schedule()) == ids
        assert s.loop.schedule()[0].next_due_ns == 100 * MS
        assert s.loop.schedule()[1] is before.tasks[1]
        s.assert_finished((command,), count=1, revision=0)
