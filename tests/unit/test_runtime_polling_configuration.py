"""RED acceptance for RPC-01..09; deterministic gates, no hardware."""

import asyncio
from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime
from inspect import signature
from unittest.mock import AsyncMock, Mock, call

import pytest

from subaru_mcp.collector.executor import DiagnosticReadingExecutor
from subaru_mcp.collector.loop import TelemetryCollectionLoop
from subaru_mcp.collector.model import SessionConfig, SessionState
from subaru_mcp.collector.owner import DiagnosticSessionOwner
from subaru_mcp.collector.waiter import AsyncioCollectionWaiter
from subaru_mcp.elm.driver import ElmResponseError
from subaru_mcp.obd.client import ObdClient, ObdReading
from subaru_mcp.registry.capability import CapabilityStatus, ResolvedParameter
from subaru_mcp.registry.model import (
    Capability,
    ParameterDefinition,
    Priority,
    Protocol,
)
from subaru_mcp.registry.resolved_catalog import ResolvedParameterCatalog
from subaru_mcp.scheduler.configuration import PollingOverride
from subaru_mcp.scheduler.model import PollingTask
from subaru_mcp.ssm.client import SsmClient, SsmReading
from subaru_mcp.telemetry.clock import ManualClock
from subaru_mcp.telemetry.quality import FailureKind, TelemetryFailure

MS = 1_000_000
TIMEOUT = 2


def parameter(
    name,
    address=12,
    *,
    protocol=Protocol.OBD,
    status=CapabilityStatus.SUPPORTED,
    length=None,
):
    obd = protocol is Protocol.OBD
    definition = ParameterDefinition(
        name,
        name,
        "",
        protocol,
        address,
        length if length is not None else (2 if obd and address == 12 else 1),
        "unit",
        "obd_pid" if obd else "identity",
        None if obd else Capability(55, 4),
        Priority.CRITICAL,
        10,
        "synthetic",
    )
    return ResolvedParameter(definition, status, "synthetic evidence")


def fixture(protocol=Protocol.OBD):
    clock = ManualClock(utc_start=datetime(2026, 1, 1, tzinfo=UTC))
    config = SessionConfig("runtime-session", protocol)
    obd = protocol is Protocol.OBD
    client = Mock(spec=ObdClient if obd else SsmClient)
    read = client.read if obd else client.read_address

    async def response(address):
        clock.advance_ns(20 * MS)
        return (
            ObdReading(address, 42.0, ("synthetic",))
            if obd
            else SsmReading(address, 17, b"\xe8\x11")
        )

    read.side_effect = response
    executor = DiagnosticReadingExecutor(
        config, clock, **({"obd_client": client} if obd else {"ssm_client": client})
    )
    parameters = (
        (
            parameter("rpm"),
            parameter("coolant", 5),
            parameter("load", 4),
            parameter("speed", 13),
            parameter("timing", 14),
        )
        if obd
        else (
            parameter("roughness", 0xD9, protocol=protocol),
            parameter("other", 0xD8, protocol=protocol),
        )
    )
    catalog = ResolvedParameterCatalog(parameters)
    tasks = tuple(PollingTask(p, 100 * MS, 0) for p in parameters)
    return config, clock, executor, read, catalog, tasks


class ObservedWaiter(AsyncioCollectionWaiter):
    """Report entry and delegate to the production interruptible waiter."""

    def __init__(self):
        self.entries = asyncio.Queue()
        self.event = None

    async def wait(self, *, deadline_ns, clock, wake_event):
        self.event = wake_event
        self.entries.put_nowait(deadline_ns)
        await super().wait(deadline_ns=deadline_ns, clock=clock, wake_event=wake_event)

    async def next_entry(self):
        return await asyncio.wait_for(self.entries.get(), TIMEOUT)


def make_loop(f, tasks=None, *, waiter=None, catalog=None):
    config, clock, executor, _, default_catalog, default_tasks = f
    # Deliberate RED assertion: report the unimplemented API rather than a fixture error.
    assert "catalog" in signature(TelemetryCollectionLoop).parameters, (
        "RPC-01: missing catalog keyword"
    )
    return TelemetryCollectionLoop(
        config,
        clock,
        executor,
        default_tasks[:1] if tasks is None else tasks,
        catalog=default_catalog if catalog is None else catalog,
        waiter=waiter,
    )


def snapshot(target):
    method = getattr(target, "configuration_snapshot", None)
    assert callable(method), "RPC-02: missing configuration_snapshot()"
    return method()


def request(target, overrides):
    method = getattr(target, "request_reconfiguration", None)
    assert callable(method), "RPC-02: missing request_reconfiguration()"
    assert method(overrides) is None


async def cancel_and_join(running):
    if not running.done():
        running.cancel()
    await asyncio.gather(running, return_exceptions=True)


@pytest.mark.parametrize("protocol", list(Protocol))
def test_constructor_catalog_initial_snapshot_no_io(protocol):  # A02, A17
    f = fixture(protocol)
    config, clock, _, read, _, tasks = f
    with_clock = Mock(wraps=clock)
    client = Mock(spec=ObdClient if protocol is Protocol.OBD else SsmClient)
    if protocol is Protocol.SSM:
        client.require_definition = Mock(name="require_definition")
    executor = DiagnosticReadingExecutor(
        config,
        with_clock,
        **(
            {"obd_client": client}
            if protocol is Protocol.OBD
            else {"ssm_client": client}
        ),
    )
    f = (config, with_clock, executor, read, f[4], tasks)
    initial = tasks[:1]
    loop = make_loop(f, initial)
    state = snapshot(loop)
    assert state.tasks is initial
    assert loop.schedule() is initial
    assert state.revision == 0 and state.pending is False
    assert with_clock.mock_calls == client.mock_calls == []
    if protocol is Protocol.SSM:
        client.require_definition.assert_called_once_with(
            initial[0].parameter.definition, for_read=False
        )
    with pytest.raises(FrozenInstanceError):
        state.revision = 8


@pytest.mark.parametrize(
    "case", ["type", "stale", "missing", "unsupported", "protocol", "multibyte"]
)
def test_constructor_rejects_bad_catalog_or_schedule(case):  # A02
    f = fixture(Protocol.SSM if case == "multibyte" else Protocol.OBD)
    config, clock, executor, read, catalog, tasks = f
    task = tasks[0]
    if case == "type":
        catalog = object()
    elif case == "stale":
        task = replace(
            task, parameter=replace(task.parameter, reason="different evidence")
        )
    elif case == "missing":
        catalog = ResolvedParameterCatalog()
    elif case == "unsupported":
        catalog = ResolvedParameterCatalog(
            (replace(task.parameter, status=CapabilityStatus.UNSUPPORTED),)
        )
    elif case == "protocol":
        p = parameter("roughness", 0xD9, protocol=Protocol.SSM)
        catalog = ResolvedParameterCatalog((p,))
        task = PollingTask(p, 100 * MS, 0)
    else:
        p = parameter("roughness", 0xD9, protocol=Protocol.SSM, length=2)
        catalog = ResolvedParameterCatalog((p,))
        task = PollingTask(p, 100 * MS, 0)
    with pytest.raises(ValueError):
        make_loop(
            (config, clock, executor, read, catalog, tasks), (task,), catalog=catalog
        )
    read.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["run", "run_records"])
async def test_legacy_without_catalog_rejects_reconfiguration(mode):  # A01
    config, clock, executor, read, _, tasks = fixture()
    loop = TelemetryCollectionLoop(config, clock, executor, tasks[:1])
    assert snapshot(loop).tasks == tasks[:1]
    with pytest.raises(RuntimeError):
        request(loop, ())
    records = []

    async def publish(record):
        records.append(record)
        with pytest.raises(RuntimeError):
            request(loop, (PollingOverride("rpm", enabled=False),))
        loop.request_stop()

    await asyncio.wait_for(getattr(loop, mode)(publish), TIMEOUT)
    assert [r.sequence for r in records] == [0]
    read.assert_awaited_once_with(12)
    assert snapshot(loop).revision == 0 and not snapshot(loop).pending


@pytest.mark.asyncio
async def test_invalid_batches_never_publish_or_wake():  # A03, A09
    f = fixture()
    _, _, _, read, catalog, _ = f
    catalog = ResolvedParameterCatalog(
        (
            *catalog.parameters(),
            parameter("unknown", status=CapabilityStatus.UNKNOWN),
            parameter("unsupported", status=CapabilityStatus.UNSUPPORTED),
            parameter("ssm", 0xD9, protocol=Protocol.SSM),
        )
    )
    waiter = ObservedWaiter()
    loop = make_loop(f, (), waiter=waiter, catalog=catalog)
    running = asyncio.create_task(loop.run_records(AsyncMock()))
    try:
        assert await waiter.next_entry() is None
        before = snapshot(loop)
        batches = (
            [PollingOverride("rpm", enabled=True)],
            (None,),
            (
                PollingOverride("rpm", enabled=True),
                PollingOverride("missing", enabled=True),
            ),
            (
                PollingOverride("rpm", enabled=True),
                PollingOverride("rpm", enabled=False),
            ),
            (PollingOverride("unknown", enabled=True),),
            (PollingOverride("unsupported", enabled=False),),
            (PollingOverride("ssm", enabled=True),),
            (PollingOverride("rpm", enabled=False, target_hz=5),),
            (PollingOverride("rpm", target_hz=5),),
            (PollingOverride("rpm", priority=Priority.LOW),),
        )
        for batch in batches:
            with pytest.raises(ValueError):
                request(loop, batch)
            assert snapshot(loop) == before
            assert not waiter.event.is_set()
        # Admission precedes validation while slot occupied.
        request(loop, ())
        with pytest.raises(RuntimeError):
            request(loop, [None])
        assert snapshot(loop).pending
        assert await waiter.next_entry() is None
        assert snapshot(loop) == before
        loop.request_stop()
        await asyncio.wait_for(running, TIMEOUT)
        read.assert_not_called()
    finally:
        await cancel_and_join(running)


@pytest.mark.asyncio
async def test_multibyte_ssm_activation_rejected():  # A03
    f = fixture(Protocol.SSM)
    p = parameter("multi", 0xD9, protocol=Protocol.SSM, length=2)
    catalog = ResolvedParameterCatalog((*f[4].parameters(), p))
    waiter = ObservedWaiter()
    loop = make_loop(f, (), waiter=waiter, catalog=catalog)
    running = asyncio.create_task(loop.run(AsyncMock()))
    try:
        await waiter.next_entry()
        initial = snapshot(loop)
        with pytest.raises(ValueError):
            request(loop, (PollingOverride("multi", enabled=True),))
        assert snapshot(loop) == initial and not waiter.event.is_set()
        f[3].assert_not_called()
    finally:
        await cancel_and_join(running)


@pytest.mark.asyncio
async def test_atomic_batch_order_deadlines_and_identity():  # A04
    f = fixture()
    _, clock, _, read, catalog, tasks = f
    # All initial tasks are not due. Load and speed begin disabled.
    rpm, coolant, _load, _speed, timing = tasks
    initial = tuple(replace(t, next_due_ns=60_000 * MS) for t in (rpm, coolant, timing))
    waiter = ObservedWaiter()
    loop = make_loop(f, initial, waiter=waiter)
    observed = []
    original_read = read.side_effect

    async def capture(address):
        observed.append(snapshot(loop))
        return await original_read(address)

    read.side_effect = capture
    records = []

    async def publish(record):
        records.append(record)
        loop.request_stop()

    running = asyncio.create_task(loop.run_records(publish))
    try:
        assert await waiter.next_entry() == 60_000 * MS
        request(
            loop,
            (
                PollingOverride("speed", enabled=True),
                PollingOverride("rpm", target_hz=5),
                PollingOverride("coolant", enabled=False),
                PollingOverride("load", enabled=True),
            ),
        )
        assert snapshot(loop).tasks == initial
        assert snapshot(loop).pending and snapshot(loop).revision == 0
        # The application time, not the submission time, sets new deadlines.
        clock.advance_ns(50 * MS)
        await asyncio.wait_for(running, TIMEOUT)
        state = observed[0]
        assert state.revision == 1 and not state.pending
        assert [t.parameter.definition.id for t in state.tasks] == [
            "rpm",
            "timing",
            "load",
            "speed",
        ]
        assert state.tasks[0].interval_ns == 200 * MS
        assert state.tasks[0].next_due_ns == 250 * MS
        assert state.tasks[1] is initial[2]
        assert state.tasks[2].next_due_ns == state.tasks[3].next_due_ns == 50 * MS
        assert catalog.get("rpm").definition.target_hz == 10
        assert [r.parameter_id for r in records] == ["load"]
        read.assert_awaited_once_with(4)
    finally:
        await cancel_and_join(running)


@pytest.mark.asyncio
async def test_noops_keep_revision_due_time_and_identity():  # A05, A09
    f = fixture()
    initial = (replace(f[5][0], next_due_ns=60_000 * MS),)
    waiter = ObservedWaiter()
    loop = make_loop(f, initial, waiter=waiter)
    running = asyncio.create_task(loop.run_records(AsyncMock()))
    try:
        assert await waiter.next_entry() == initial[0].next_due_ns
        for overrides in ((), (PollingOverride("rpm", target_hz=10),)):
            request(loop, overrides)
            assert snapshot(loop).pending
            assert await waiter.next_entry() == initial[0].next_due_ns
            state = snapshot(loop)
            assert not state.pending and state.revision == 0
            assert state.tasks[0] is initial[0]
        f[3].assert_not_called()
        loop.request_stop()
        await asyncio.wait_for(running, TIMEOUT)
    finally:
        await cancel_and_join(running)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["run", "run_records"])
async def test_inflight_update_commits_at_boundary(mode):  # A06, A08
    f = fixture()
    _, clock, _, read, _, tasks = f
    entered, release = asyncio.Event(), asyncio.Event()
    waiter = ObservedWaiter()
    loop = make_loop(f, waiter=waiter)
    records = []

    async def response(address):
        entered.set()
        await release.wait()
        clock.advance_ns(20 * MS)
        return ObdReading(address, 42, ("synthetic",))

    read.side_effect = response

    async def publish(record):
        records.append(record)
        assert snapshot(loop).pending
        assert snapshot(loop).revision == 0
        assert loop.schedule()[0].next_due_ns == 100 * MS
        clock.advance_ns(230 * MS)

    running = asyncio.create_task(getattr(loop, mode)(publish))
    try:
        await asyncio.wait_for(entered.wait(), TIMEOUT)
        request(loop, (PollingOverride("rpm", target_hz=5),))
        assert loop.schedule()[0] is tasks[0]
        assert loop.next_sequence == 0
        release.set()
        assert await waiter.next_entry() == 450 * MS
        state = snapshot(loop)
        assert state.revision == 1 and not state.pending
        assert state.tasks[0].interval_ns == 200 * MS
        assert state.tasks[0].next_due_ns == 450 * MS
        assert [r.sequence for r in records] == [0]
        assert loop.next_sequence == 1
        read.assert_awaited_once_with(12)
        loop.request_stop()
        await asyncio.wait_for(running, TIMEOUT)
    finally:
        await cancel_and_join(running)


@pytest.mark.asyncio
async def test_callback_boundary_priority_only_preserves_committed_due():  # A07, A17
    f = fixture()
    waiter = ObservedWaiter()
    loop = make_loop(f, waiter=waiter)
    entered, release = asyncio.Event(), asyncio.Event()

    async def publish(record):
        assert record.sequence == 0
        before = snapshot(loop)
        assert before.tasks[0].next_due_ns == 100 * MS
        assert before.revision == 0
        request(loop, (PollingOverride("rpm", priority=Priority.LOW),))
        entered.set()
        await release.wait()
        assert snapshot(loop).tasks == before.tasks

    running = asyncio.create_task(loop.run_records(publish))
    try:
        await asyncio.wait_for(entered.wait(), TIMEOUT)
        assert snapshot(loop).pending and snapshot(loop).revision == 0
        assert loop.schedule()[0].parameter.definition.priority is Priority.CRITICAL
        f[1].advance_ns(10 * MS)
        release.set()
        assert await waiter.next_entry() == 100 * MS
        state = snapshot(loop)
        assert state.revision == 1 and not state.pending
        assert state.tasks[0].parameter.definition.priority is Priority.LOW
        assert state.tasks[0].next_due_ns == 100 * MS
        assert loop.next_sequence == 1
        loop.request_stop()
        await asyncio.wait_for(running, TIMEOUT)
    finally:
        await cancel_and_join(running)


@pytest.mark.asyncio
@pytest.mark.parametrize("empty", [True, False])
async def test_idle_wait_interrupts_without_stopping(empty):  # A08, A09
    f = fixture()
    initial = () if empty else (replace(f[5][0], next_due_ns=60_000 * MS),)
    waiter = ObservedWaiter()
    loop = make_loop(f, initial, waiter=waiter)
    records = []

    async def publish(record):
        records.append(record)
        if len(records) == 1:
            request(
                loop,
                (
                    PollingOverride("coolant", enabled=False),
                    PollingOverride("load", enabled=True),
                ),
            )
        else:
            loop.request_stop()

    running = asyncio.create_task(loop.run_records(publish))
    try:
        assert await waiter.next_entry() == (None if empty else 60_000 * MS)
        request(loop, (PollingOverride("coolant", enabled=True),))
        with pytest.raises(RuntimeError):
            request(loop, (PollingOverride("load", enabled=True),))
        await asyncio.wait_for(running, TIMEOUT)
        assert [r.parameter_id for r in records] == ["coolant", "load"]
        assert [r.sequence for r in records] == [0, 1]
        assert f[3].await_args_list == [call(5), call(4)]
        assert snapshot(loop).revision == 2 and not snapshot(loop).pending
    finally:
        await cancel_and_join(running)


@pytest.mark.asyncio
async def test_stop_before_run_and_invalid_callback_do_not_enable_admission():  # A10, A15
    f = fixture()
    loop = make_loop(f)
    with pytest.raises(RuntimeError):
        request(loop, [None])
    with pytest.raises(ValueError):
        await loop.run_records(None)
    loop.request_stop()
    with pytest.raises(RuntimeError):
        request(loop, ())
    await loop.run_records(AsyncMock())
    assert snapshot(loop).revision == 0 and not snapshot(loop).pending
    f[3].assert_not_called()
    with pytest.raises(RuntimeError):
        await loop.run(AsyncMock())
    with pytest.raises(RuntimeError):
        request(loop, ())


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["wait", "read", "callback"])
async def test_stop_wins_pending_at_boundary(phase):  # A10
    f = fixture()
    waiter = ObservedWaiter()
    initial = () if phase == "wait" else f[5][:1]
    loop = make_loop(f, initial, waiter=waiter)
    entered, release = asyncio.Event(), asyncio.Event()
    records = []
    response = f[3].side_effect

    async def read(address):
        if phase == "read":
            entered.set()
            await release.wait()
        return await response(address)

    f[3].side_effect = read

    async def publish(record):
        records.append(record)
        if phase == "callback":
            entered.set()
            await release.wait()

    running = asyncio.create_task(loop.run_records(publish))
    try:
        if phase == "wait":
            await waiter.next_entry()
        else:
            await asyncio.wait_for(entered.wait(), TIMEOUT)
        request(loop, (PollingOverride("coolant", enabled=True),))
        loop.request_stop()
        loop.request_stop()
        with pytest.raises(RuntimeError):
            request(loop, ())
        release.set()
        await asyncio.wait_for(running, TIMEOUT)
        assert snapshot(loop).revision == 0 and not snapshot(loop).pending
        assert [t.parameter.definition.id for t in loop.schedule()] == (
            [] if phase == "wait" else ["rpm"]
        )
        assert (
            len(records)
            == loop.next_sequence
            == f[3].await_count
            == (0 if phase == "wait" else 1)
        )
    finally:
        await cancel_and_join(running)


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["wait", "read", "callback"])
async def test_cancellation_discards_pending(phase):  # A11
    f = fixture()
    waiter = ObservedWaiter()
    initial = () if phase == "wait" else f[5][:1]
    loop = make_loop(f, initial, waiter=waiter)
    entered = asyncio.Event()
    records = []
    response = f[3].side_effect

    async def read(address):
        if phase == "read":
            entered.set()
            await asyncio.Future()
        return await response(address)

    f[3].side_effect = read

    async def publish(record):
        records.append(record)
        if phase == "callback":
            entered.set()
            await asyncio.Future()

    running = asyncio.create_task(loop.run_records(publish))
    try:
        if phase == "wait":
            await waiter.next_entry()
        else:
            await asyncio.wait_for(entered.wait(), TIMEOUT)
        request(loop, (PollingOverride("coolant", enabled=True),))
        running.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(running, TIMEOUT)
        assert snapshot(loop).revision == 0 and not snapshot(loop).pending
        assert len(records) == loop.next_sequence == int(phase == "callback")
        assert f[3].await_count == int(phase != "wait")
        with pytest.raises(RuntimeError):
            request(loop, ())
    finally:
        await cancel_and_join(running)


@pytest.mark.asyncio
@pytest.mark.parametrize("valid", [True, False])
async def test_no_data_policy_precedes_reconfiguration(valid):  # A12
    f = fixture()
    loop = make_loop(f)
    error = ElmResponseError("NO DATA")
    original = f[3].side_effect

    async def read(address):
        if address == 12:
            raise error
        return await original(address)

    f[3].side_effect = read
    records = []

    async def publish(record):
        records.append(record)
        if record.sequence == 0:
            request(
                loop,
                (
                    PollingOverride("rpm", enabled=False),
                    PollingOverride("coolant", enabled=True),
                ),
            )
            assert snapshot(loop).pending
        else:
            loop.request_stop()

    def session_valid():
        assert snapshot(loop).revision == 0 and snapshot(loop).pending
        return valid

    run = loop.run_records(publish, session_valid=session_valid)
    if valid:
        await asyncio.wait_for(run, TIMEOUT)
        assert [r.parameter_id for r in records] == ["rpm", "coolant"]
        assert [r.sequence for r in records] == [0, 1]
        assert snapshot(loop).revision == 1
        assert f[3].await_args_list == [call(12), call(5)]
    else:
        with pytest.raises(ElmResponseError) as caught:
            await asyncio.wait_for(run, TIMEOUT)
        assert caught.value is error
        assert snapshot(loop).revision == 0
        f[3].assert_awaited_once_with(12)
    assert isinstance(records[0], TelemetryFailure)
    assert records[0].kind is FailureKind.NO_DATA
    assert not snapshot(loop).pending


@pytest.mark.asyncio
async def test_fatal_error_wins_even_with_update_and_stop():  # A12
    f = fixture()
    loop = make_loop(f)
    error = TimeoutError("fatal")
    f[3].side_effect = error

    async def publish(record):
        assert isinstance(record, TelemetryFailure)
        request(loop, (PollingOverride("coolant", enabled=True),))
        loop.request_stop()

    with pytest.raises(TimeoutError) as caught:
        await asyncio.wait_for(loop.run_records(publish), TIMEOUT)
    assert caught.value is error
    assert loop.next_sequence == 1
    assert snapshot(loop).revision == 0 and not snapshot(loop).pending
    f[3].assert_awaited_once_with(12)


@pytest.mark.asyncio
async def test_unexpected_executor_error_discards_accepted_batch():  # A13
    f = fixture()
    loop = make_loop(f)
    error = RuntimeError("unexpected executor error")

    async def execute(*args, **kwargs):
        request(loop, (PollingOverride("coolant", enabled=True),))
        raise error

    f[2].execute_record = AsyncMock(side_effect=execute)
    callback = AsyncMock()
    with pytest.raises(RuntimeError) as caught:
        await asyncio.wait_for(loop.run_records(callback), TIMEOUT)
    assert caught.value is error
    assert loop.next_sequence == 0
    assert loop.schedule() == f[5][:1]
    assert snapshot(loop).revision == 0 and not snapshot(loop).pending
    callback.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("application_clock_fails", [False, True])
async def test_callback_or_application_error_no_partial_publication(
    application_clock_fails,
):  # A13
    f = fixture()
    loop = make_loop(f)
    error = RuntimeError("primary")
    before = []

    async def publish(record):
        before.append(loop.schedule())
        request(
            loop,
            (
                PollingOverride("rpm", enabled=False),
                PollingOverride("coolant", enabled=True),
            ),
        )
        if application_clock_fails:
            f[1].monotonic_ns = Mock(side_effect=error)
        else:
            raise error

    with pytest.raises(RuntimeError) as caught:
        await asyncio.wait_for(loop.run_records(publish), TIMEOUT)
    assert caught.value is error
    assert loop.schedule() == before[0]
    assert snapshot(loop).revision == 0 and not snapshot(loop).pending
    assert loop.next_sequence == 1
    f[3].assert_awaited_once_with(12)


@pytest.mark.asyncio
async def test_owner_admission_and_cleanup():  # A14, A15
    f = fixture()
    loop = make_loop(f)
    initialized, closed = [], []

    async def initialize():
        initialized.append(True)
        assert owner.snapshot().state is SessionState.STARTING
        with pytest.raises(RuntimeError):
            request(owner, ())

    async def close():
        closed.append(True)
        assert owner.snapshot().state is SessionState.STOPPING
        assert not snapshot(owner).pending
        with pytest.raises(RuntimeError):
            request(owner, ())

    owner = DiagnosticSessionOwner(
        f[0], f[1], loop, initialize=initialize, close=close, session_valid=lambda: True
    )
    assert owner.snapshot().state is SessionState.CREATED
    with pytest.raises(RuntimeError):
        request(owner, ())
    records = []

    async def publish(record):
        records.append(record)
        assert owner.snapshot().state is SessionState.RUNNING
        assert snapshot(owner) == snapshot(loop)
        if record.sequence == 0:
            with pytest.raises(RuntimeError):
                await owner.run(publish)
            with pytest.raises(RuntimeError):
                await loop.run(AsyncMock())
            request(
                owner,
                (
                    PollingOverride("rpm", enabled=False),
                    PollingOverride("coolant", enabled=True),
                ),
            )
        else:
            assert snapshot(owner).revision == 1
            owner.request_stop()
            # Lifecycle can still be RUNNING; synchronous stop latch closes admission.
            with pytest.raises(RuntimeError):
                request(owner, ())

    with pytest.raises(ValueError):
        await owner.run(None)
    await asyncio.wait_for(owner.run(publish), TIMEOUT)
    assert [r.parameter_id for r in records] == ["rpm", "coolant"]
    assert owner.snapshot().state is SessionState.STOPPED
    assert initialized == closed == [True]
    assert snapshot(owner).revision == 1
    with pytest.raises(RuntimeError):
        request(owner, ())
    with pytest.raises(RuntimeError):
        await owner.run(publish)


@pytest.mark.asyncio
async def test_owner_failed_state_rejects_requests():  # A14
    f = fixture()
    loop = make_loop(f)
    close = AsyncMock()
    owner = DiagnosticSessionOwner(
        f[0],
        f[1],
        loop,
        initialize=AsyncMock(),
        close=close,
        session_valid=lambda: True,
    )
    error = RuntimeError("publish")

    async def publish(record):
        request(owner, (PollingOverride("coolant", enabled=True),))
        raise error

    with pytest.raises(RuntimeError) as caught:
        await asyncio.wait_for(owner.run(publish), TIMEOUT)
    assert caught.value is error
    assert owner.snapshot().state is SessionState.FAILED
    assert not snapshot(owner).pending and snapshot(owner).revision == 0
    close.assert_awaited_once()
    with pytest.raises(RuntimeError):
        request(owner, ())


def test_request_api_rejects_inactive_legacy_loop():
    """A01/A03: request API must exist even when configuration is unavailable."""
    config, clock, executor, _, _, tasks = fixture()
    loop = TelemetryCollectionLoop(config, clock, executor, tasks[:1])
    with pytest.raises(RuntimeError):
        request(loop, ())


def test_owner_exposes_snapshot_and_rejects_created_state():
    """A14: owner facade exists even before the loop starts."""
    config, clock, executor, _, _, tasks = fixture()
    loop = TelemetryCollectionLoop(config, clock, executor, tasks[:1])
    owner = DiagnosticSessionOwner(
        config,
        clock,
        loop,
        initialize=AsyncMock(),
        close=AsyncMock(),
        session_valid=lambda: True,
    )
    with pytest.raises(RuntimeError):
        request(owner, ())
    assert snapshot(owner) == snapshot(loop)


@pytest.mark.asyncio
async def test_legacy_sample_read_failure_discards_pending_without_commit():
    """A07/A08: legacy run remains fail-fast even after admitting an update."""
    f = fixture()
    loop = make_loop(f)
    primary = RuntimeError("legacy read failure")

    async def read(address):
        request(loop, (PollingOverride("coolant", enabled=True),))
        raise primary

    f[3].side_effect = read
    publish = AsyncMock()
    with pytest.raises(RuntimeError) as caught:
        await asyncio.wait_for(loop.run(publish), TIMEOUT)
    assert caught.value is primary
    assert loop.next_sequence == 0 and loop.schedule() == f[5][:1]
    assert snapshot(loop).revision == 0 and not snapshot(loop).pending
    publish.assert_not_awaited()
    f[3].assert_awaited_once_with(12)
