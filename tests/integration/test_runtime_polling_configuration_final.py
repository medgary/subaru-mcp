"""Final RPC acceptance: configuration boundaries on real loopback TCP."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime

import pytest
from ssm_policy_fixtures_tcp import simulator_policy
from test_runtime_polling_configuration_tcp import registry

from subaru_mcp.collector.executor import DiagnosticReadingExecutor
from subaru_mcp.collector.loop import TelemetryCollectionLoop
from subaru_mcp.collector.model import SessionConfig, SessionState
from subaru_mcp.collector.owner import DiagnosticSessionOwner
from subaru_mcp.collector.waiter import AsyncioCollectionWaiter
from subaru_mcp.elm.driver import ElmDriver, ElmProtocolError, ElmResponseError
from subaru_mcp.exceptions import TransportDisconnected, TransportTimeout
from subaru_mcp.obd.client import ObdClient
from subaru_mcp.registry.capability import CapabilityStatus
from subaru_mcp.registry.model import Protocol
from subaru_mcp.registry.resolved_catalog import resolve_registry
from subaru_mcp.scheduler.configuration import PollingOverride
from subaru_mcp.scheduler.model import build_schedule
from subaru_mcp.simulator.diagnostic import DiagnosticScenario
from subaru_mcp.simulator.faults import (
    Fault,
    FaultInjectionEngine,
    FaultKind,
    ScheduledFault,
)
from subaru_mcp.simulator.server import SimulatorServer
from subaru_mcp.ssm.client import SsmClient
from subaru_mcp.ssm.factory import create_ssm_transport
from subaru_mcp.telemetry.clock import ManualClock
from subaru_mcp.telemetry.model import TelemetrySample
from subaru_mcp.telemetry.quality import FailureKind, TelemetryFailure
from subaru_mcp.transport.tcp import TcpTransport

PROTOCOLS = [
    pytest.param(Protocol.OBD, "6", id="obd-can"),
    pytest.param(Protocol.SSM, "6", id="ssm-can"),
    pytest.param(Protocol.SSM, "3", id="ssm-kline"),
]


class ObservedWaiter(AsyncioCollectionWaiter):
    def __init__(self):
        self.deadlines = asyncio.Queue()

    async def wait(self, *, deadline_ns, clock, wake_event):
        self.deadlines.put_nowait(deadline_ns)
        await super().wait(deadline_ns=deadline_ns, clock=clock, wake_event=wake_event)


@dataclass
class Session:
    owner: DiagnosticSessionOwner
    loop: TelemetryCollectionLoop
    scenario: DiagnosticScenario
    server: SimulatorServer
    wire: TcpTransport
    closes: list
    ids: tuple[str, str]
    values: tuple[int, int]
    commands: tuple[str, str]
    before: tuple[str, ...]

    def switch(self, target):
        self.owner.request_reconfiguration(
            (
                PollingOverride(self.ids[1 - target], enabled=False),
                PollingOverride(self.ids[target], enabled=True),
            )
        )
        assert self.owner.configuration_snapshot().pending

    def assert_config(self, revision, active):
        snapshot = self.owner.configuration_snapshot()
        assert snapshot.revision == revision
        assert not snapshot.pending
        assert tuple(t.parameter.definition.id for t in snapshot.tasks) == active
        assert self.loop.schedule() is snapshot.tasks

    def assert_records(self, records, indices):
        assert [r.sequence for r in records] == list(range(len(indices)))
        assert [r.parameter_id for r in records] == [self.ids[i] for i in indices]
        assert self.loop.next_sequence == len(indices)
        for record, index in zip(records, indices, strict=True):
            assert record.session_id == "runtime-final"
            assert record.protocol is self.loop.config.protocol
            if isinstance(record, TelemetrySample):
                assert record.value == self.values[index]

    def assert_finished(self, state, indices, revision, active):
        assert self.owner.snapshot().state is state
        assert self.closes == [True] and not self.wire.connected
        assert self.server.commands == self.before + tuple(
            self.commands[i] for i in indices
        )
        self.assert_config(revision, active)
        with pytest.raises(RuntimeError):
            self.owner.request_reconfiguration(())


@asynccontextmanager
async def session(
    protocol,
    code,
    *,
    fault=None,
    valid=True,
    waiter=None,
    close_gate=None,
    start_with_both: bool = False,
):
    scenario = DiagnosticScenario("p0304_hot_load", protocol=code)
    scenario.advance(70)
    # The fault is on the first read of the newly activated parameter, never
    # discovery or the initial read. Assert the discovery count below.
    discovery_count = 4 if protocol is Protocol.OBD else 6
    faults = FaultInjectionEngine(
        () if fault is None else (ScheduledFault(discovery_count + 2, fault),)
    )
    server = SimulatorServer(scenario.adapter, faults=faults)
    await server.start()
    wire = TcpTransport("127.0.0.1", server.port, timeout=1)
    driver = ElmDriver(wire)
    ssm = None
    closes = []
    try:
        await wire.connect()
        if protocol is Protocol.OBD:
            for command in ("ATE0", "ATL0", "ATS0"):
                await driver.command(command)
            obd = ObdClient(driver)
            catalog = resolve_registry(
                registry(protocol), obd_evidence=await obd.discover_evidence()
            )
            clients = {"obd_client": obd}
            ids, values, commands = ("rpm", "coolant"), (3500, 93), ("010C", "0105")
        else:
            ssm = SsmClient(
                create_ssm_transport(
                    driver, {"code": code}, policy=simulator_policy(registry(protocol))
                )
            )
            catalog = resolve_registry(
                registry(protocol), ssm_identity=await ssm.initialize()
            )
            clients = {"ssm_client": ssm}
            ids, values = ("roughness_4", "roughness_3"), (17, 0)
            prefix = "" if code == "6" else "05"
            commands = (prefix + "A8000000D9", prefix + "A8000000D8")
        assert len(server.commands) == faults.request_count == discovery_count
        assert all(
            catalog.get(name).status is CapabilityStatus.SUPPORTED for name in ids
        )
        clock = ManualClock(utc_start=datetime(2026, 1, 1, tzinfo=UTC))
        config = SessionConfig("runtime-final", protocol)
        executor = DiagnosticReadingExecutor(config, clock, **clients)
        tasks = build_schedule(catalog, protocol=protocol, start_ns=0)
        assert tuple(t.parameter.definition.id for t in tasks) == ids
        initial_tasks = tasks if start_with_both else tasks[:1]
        loop = TelemetryCollectionLoop(
            config, clock, executor, initial_tasks, catalog=catalog, waiter=waiter
        )

        async def initialize():
            assert wire.connected

        async def close():
            closes.append(True)
            if close_gate is not None:
                await close_gate()
            if ssm is not None:
                await ssm.close()
            await wire.close()

        owner = DiagnosticSessionOwner(
            config,
            clock,
            loop,
            initialize=initialize,
            close=close,
            session_valid=lambda: valid and wire.connected,
        )
        yield Session(
            owner,
            loop,
            scenario,
            server,
            wire,
            closes,
            ids,
            values,
            commands,
            server.commands,
        )
    finally:
        if ssm is not None:
            await ssm.close()
        await wire.close()
        await server.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol,code", PROTOCOLS)
async def test_empty_schedule_wakes_and_switches_twice(protocol, code):
    waiter = ObservedWaiter()
    async with session(protocol, code, waiter=waiter) as s:
        records = []

        async def publish(record):
            records.append(record)
            assert isinstance(record, TelemetrySample)
            if record.sequence == 0:
                s.owner.request_reconfiguration(
                    (PollingOverride(s.ids[0], enabled=False),)
                )
            elif record.sequence == 1:
                s.assert_config(2, (s.ids[1],))
                s.switch(0)
            else:
                s.assert_config(3, (s.ids[0],))
                s.owner.request_stop()

        task = asyncio.create_task(s.owner.run(publish))
        try:
            assert await asyncio.wait_for(waiter.deadlines.get(), 3) is None
            s.assert_config(1, ())
            assert s.server.commands == (*s.before, s.commands[0])
            with pytest.raises(ValueError):
                s.owner.request_reconfiguration(
                    (
                        PollingOverride(s.ids[1], enabled=True),
                        PollingOverride("unknown_parameter", enabled=True),
                    )
                )
            s.assert_config(1, ())
            assert s.server.commands == (*s.before, s.commands[0])
            s.owner.request_reconfiguration((PollingOverride(s.ids[1], enabled=True),))
            await asyncio.wait_for(task, 5)
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        s.assert_records(records, (0, 1, 0))
        s.assert_finished(SessionState.STOPPED, (0, 1, 0), 3, (s.ids[0],))


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol,code", PROTOCOLS)
@pytest.mark.parametrize(
    "fault,error,kind",
    [
        (Fault(FaultKind.NO_RESPONSE), TransportTimeout, FailureKind.TIMEOUT),
        (Fault(FaultKind.DISCONNECT), TransportDisconnected, FailureKind.DISCONNECTED),
        (Fault(FaultKind.CORRUPTION), ElmProtocolError, FailureKind.PROTOCOL_ERROR),
        (Fault(FaultKind.TRUNCATION, size=2), TransportTimeout, FailureKind.TIMEOUT),
    ],
    ids=["timeout", "disconnect", "corruption", "truncation"],
)
async def test_fatal_fault_after_switch_discards_pending(
    protocol, code, fault, error, kind
):
    async with session(protocol, code, fault=fault) as s:
        records = []
        admitted = []

        async def publish(record):
            records.append(record)
            if record.sequence == 0:
                assert isinstance(record, TelemetrySample)
                s.switch(1)
            else:
                assert isinstance(record, TelemetryFailure)
                assert record.kind is kind
                s.assert_config(1, (s.ids[1],))
                s.switch(0)
                s.owner.request_stop()
                admitted.append(True)

        with pytest.raises(error):
            await asyncio.wait_for(s.owner.run(publish), 5)
        assert admitted == [True]
        assert isinstance(records[1], TelemetryFailure) and records[1].kind is kind
        s.assert_records(records, (0, 1))
        s.assert_finished(SessionState.FAILED, (0, 1), 1, (s.ids[1],))


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol,code", PROTOCOLS)
async def test_fragmented_response_after_switch(protocol, code):
    async with session(
        protocol, code, fault=Fault(FaultKind.FRAGMENTATION, size=1)
    ) as s:
        records = []

        async def publish(record):
            records.append(record)
            assert isinstance(record, TelemetrySample)
            if record.sequence == 0:
                s.switch(1)
            else:
                s.assert_config(1, (s.ids[1],))
                s.owner.request_stop()

        await asyncio.wait_for(s.owner.run(publish), 5)
        s.assert_records(records, (0, 1))
        s.assert_finished(SessionState.STOPPED, (0, 1), 1, (s.ids[1],))


@pytest.mark.asyncio
@pytest.mark.parametrize("valid", [True, False], ids=["recoverable", "fatal"])
async def test_obd_no_data_decides_before_pending_switch(valid):
    async with session(Protocol.OBD, "6", valid=valid) as s:
        records = []
        admitted = []

        async def publish(record):
            records.append(record)
            if record.sequence == 0:
                assert isinstance(record, TelemetrySample)
                # Retain RPM, remove coolant after capability discovery.
                s.scenario.adapter.set_obd_payloads({12: (3500 * 4).to_bytes(2, "big")})
                s.switch(1)
            elif record.sequence == 1:
                assert isinstance(record, TelemetryFailure)
                assert record.kind is FailureKind.NO_DATA
                s.assert_config(1, (s.ids[1],))
                s.switch(0)
                admitted.append(True)
            else:
                assert isinstance(record, TelemetrySample)
                s.assert_config(2, (s.ids[0],))
                s.owner.request_stop()

        if valid:
            await asyncio.wait_for(s.owner.run(publish), 5)
            s.assert_records(records, (0, 1, 0))
            s.assert_finished(SessionState.STOPPED, (0, 1, 0), 2, (s.ids[0],))
        else:
            with pytest.raises(ElmResponseError, match="NO DATA"):
                await asyncio.wait_for(s.owner.run(publish), 5)
            s.assert_records(records, (0, 1))
            s.assert_finished(SessionState.FAILED, (0, 1), 1, (s.ids[1],))
        assert admitted == [True]
        assert isinstance(records[1], TelemetryFailure)
        assert records[1].kind is FailureKind.NO_DATA


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["6", "3"], ids=["ssm-can", "ssm-kline"])
async def test_ssm_no_data_remains_fatal_after_switch(code, monkeypatch):
    async with session(Protocol.SSM, code) as s:
        records = []
        admitted = []

        async def publish(record):
            records.append(record)
            if record.sequence == 0:
                assert isinstance(record, TelemetrySample)
                # Substitute only simulator response; the actual TCP/ELM/SSM
                # client stack still receives and interprets NO DATA.
                monkeypatch.setattr(
                    s.scenario.adapter, "exchange", lambda _: b"NO DATA\r>"
                )
                s.switch(1)
            else:
                assert isinstance(record, TelemetryFailure)
                assert record.kind is FailureKind.NO_DATA
                s.assert_config(1, (s.ids[1],))
                s.switch(0)
                admitted.append(True)

        with pytest.raises(ElmResponseError, match="NO DATA"):
            await asyncio.wait_for(s.owner.run(publish), 5)
        s.assert_records(records, (0, 1))
        s.assert_finished(SessionState.FAILED, (0, 1), 1, (s.ids[1],))
        assert admitted == [True]
        assert isinstance(records[1], TelemetryFailure)
        assert records[1].kind is FailureKind.NO_DATA


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol,code", PROTOCOLS)
async def test_cancel_inflight_after_committed_switch(protocol, code):
    async with session(protocol, code, fault=Fault(FaultKind.NO_RESPONSE)) as s:
        records = []

        async def publish(record):
            records.append(record)
            assert isinstance(record, TelemetrySample)
            assert record.sequence == 0
            s.switch(1)

        task = asyncio.create_task(s.owner.run(publish))
        try:
            async with asyncio.timeout(3):
                while len(s.server.commands) < len(s.before) + 2:
                    await asyncio.sleep(0)
            assert s.server.commands == (*s.before, *s.commands)
            s.assert_config(1, (s.ids[1],))
            # Read is in flight on the second parameter; a later batch may
            # be admitted, but cancellation must discard it.
            s.switch(0)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, 5)
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        s.assert_records(records, (0,))
        s.assert_finished(SessionState.STOPPED, (0, 1), 1, (s.ids[1],))


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol,code", PROTOCOLS)
async def test_cancel_during_publication_and_repeated_during_cleanup(protocol, code):
    publishing = asyncio.Event()
    closing = asyncio.Event()
    release_close = asyncio.Event()

    async def close_gate():
        closing.set()
        await release_close.wait()

    async with session(protocol, code, close_gate=close_gate) as s:
        records = []

        async def publish(record):
            records.append(record)
            assert isinstance(record, TelemetrySample)
            if record.sequence == 0:
                s.switch(1)
            else:
                s.assert_config(1, (s.ids[1],))
                s.switch(0)
                publishing.set()
                await asyncio.Event().wait()

        task = asyncio.create_task(s.owner.run(publish))
        try:
            await asyncio.wait_for(publishing.wait(), 3)
            task.cancel()
            await asyncio.wait_for(closing.wait(), 3)
            assert s.owner.snapshot().state is SessionState.STOPPING
            s.assert_config(1, (s.ids[1],))
            assert s.wire.connected
            with pytest.raises(RuntimeError):
                s.owner.request_reconfiguration(())
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done() and s.wire.connected
            release_close.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, 5)
        finally:
            release_close.set()
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        s.assert_records(records, (0, 1))
        s.assert_finished(SessionState.STOPPED, (0, 1), 1, (s.ids[1],))


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol,code", PROTOCOLS)
async def test_publication_error_after_switch_discards_pending(protocol, code):
    async with session(protocol, code) as s:
        records = []
        failure = RuntimeError("publication failed")

        async def publish(record):
            records.append(record)
            assert isinstance(record, TelemetrySample)
            if record.sequence == 0:
                s.switch(1)
            else:
                s.assert_config(1, (s.ids[1],))
                s.switch(0)
                raise failure

        with pytest.raises(RuntimeError) as raised:
            await asyncio.wait_for(s.owner.run(publish), 5)
        assert raised.value is failure
        s.assert_records(records, (0, 1))
        s.assert_finished(SessionState.FAILED, (0, 1), 1, (s.ids[1],))
