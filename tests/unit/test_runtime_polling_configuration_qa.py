"""Extended QA of the accepted runtime configuration contract."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import AsyncMock, Mock, call

import pytest
from test_runtime_polling_configuration import (
    MS,
    TIMEOUT,
    ObservedWaiter,
    cancel_and_join,
    fixture,
    make_loop,
    parameter,
)

from subaru_mcp.collector.model import SessionState
from subaru_mcp.collector.owner import DiagnosticSessionOwner
from subaru_mcp.elm.driver import ElmResponseError
from subaru_mcp.registry.model import Priority, Protocol
from subaru_mcp.registry.resolved_catalog import ResolvedParameterCatalog
from subaru_mcp.scheduler.configuration import PollingOverride
from subaru_mcp.telemetry.quality import FailureKind, TelemetryFailure


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "protocol,name,address",
    [(Protocol.OBD, "rpm", 12), (Protocol.SSM, "roughness", 0xD9)],
)
async def test_disable_last_task_then_reenable_from_catalog_defaults(
    protocol, name, address
):
    f = fixture(protocol)
    _, clock, _, read, catalog, tasks = f
    base = tasks[0]
    custom = replace(
        base,
        parameter=replace(
            base.parameter,
            definition=replace(
                base.parameter.definition, target_hz=5, priority=Priority.LOW
            ),
        ),
        interval_ns=200 * MS,
    )
    waiter = ObservedWaiter()
    loop = make_loop(f, (custom,), waiter=waiter)
    initial = loop.configuration_snapshot()
    records = []

    async def publish(record):
        records.append(record)
        if record.sequence == 0:
            loop.request_reconfiguration((PollingOverride(name, enabled=False),))
        else:
            loop.request_stop()

    running = asyncio.create_task(loop.run_records(publish))
    try:
        assert await waiter.next_entry() is None
        empty = loop.configuration_snapshot()
        assert empty.revision == 1 and empty.tasks == () and not empty.pending
        assert read.await_count == loop.next_sequence == 1
        clock.advance_ns(55 * MS)  # 20 ms read + 55 ms idle.
        loop.request_reconfiguration((PollingOverride(name, enabled=True),))
        assert loop.configuration_snapshot().tasks == ()
        await asyncio.wait_for(running, TIMEOUT)
        state = loop.configuration_snapshot()
        assert state.revision == 2 and not state.pending
        assert state.tasks[0].parameter == catalog.get(name)
        assert state.tasks[0].interval_ns == 100 * MS
        assert state.tasks[0].next_due_ns == 175 * MS
        assert read.await_args_list == [call(address), call(address)]
        assert [r.sequence for r in records] == [0, 1]
        assert [r.monotonic_ns for r in records] == [20 * MS, 95 * MS]
        assert [r.session_id for r in records] == ["runtime-session"] * 2
        # Observations retained by callers do not become live views.
        assert initial.revision == 0 and initial.tasks[0] is custom
        assert custom.next_due_ns == 0 and empty.tasks == ()
    finally:
        await cancel_and_join(running)


@pytest.mark.asyncio
async def test_noop_invalid_batch_and_effective_change_after_nonzero_revision():
    f = fixture()
    _, clock, _, read, _, tasks = f
    original = (replace(tasks[0], next_due_ns=60_000 * MS),)
    waiter = ObservedWaiter()
    loop = make_loop(f, original, waiter=waiter)
    running = asyncio.create_task(loop.run_records(AsyncMock()))
    try:
        assert await waiter.next_entry() == original[0].next_due_ns
        loop.request_reconfiguration((PollingOverride("rpm", target_hz=5),))
        assert await waiter.next_entry() == 200 * MS
        first = loop.configuration_snapshot()
        assert first.revision == 1 and not first.pending
        assert first.tasks[0].parameter.definition.target_hz == 5

        # These synchronous public methods do not consult the session clock.
        monotonic = Mock(wraps=clock.monotonic_ns)
        utc = Mock(wraps=clock.utc_now)
        clock.monotonic_ns, clock.utc_now = monotonic, utc
        with pytest.raises(ValueError):
            loop.request_reconfiguration(
                (
                    PollingOverride("rpm", target_hz=2),
                    PollingOverride("missing", enabled=True),
                )
            )
        assert loop.configuration_snapshot() == first
        assert not waiter.event.is_set()
        loop.request_reconfiguration(
            (
                PollingOverride(
                    "rpm", enabled=True, target_hz=5, priority=Priority.CRITICAL
                ),
            )
        )
        pending = loop.configuration_snapshot()
        assert (
            pending.tasks is first.tasks and pending.revision == 1 and pending.pending
        )
        monotonic.assert_not_called()
        utc.assert_not_called()
        assert await waiter.next_entry() == 200 * MS
        noop = loop.configuration_snapshot()
        assert noop == first and noop.tasks[0] is first.tasks[0]
        assert not waiter.event.is_set()

        loop.request_reconfiguration((PollingOverride("rpm", priority=Priority.HIGH),))
        assert await waiter.next_entry() == 200 * MS
        second = loop.configuration_snapshot()
        assert second.revision == 2 and not second.pending
        assert second.tasks[0].interval_ns == 200 * MS
        assert second.tasks[0].parameter.definition.priority is Priority.HIGH
        assert first.tasks[0].parameter.definition.priority is Priority.CRITICAL
        read.assert_not_awaited()
        loop.request_stop()
        await asyncio.wait_for(running, TIMEOUT)
    finally:
        await cancel_and_join(running)


@pytest.mark.asyncio
@pytest.mark.parametrize("first_via_owner", [True, False])
@pytest.mark.parametrize("noop", [True, False])
async def test_owner_and_loop_contend_for_same_pending_slot(first_via_owner, noop):
    f = fixture()
    waiter = ObservedWaiter()
    loop = make_loop(f, waiter=waiter)
    initialize, close = AsyncMock(), AsyncMock()
    owner = DiagnosticSessionOwner(
        f[0], f[1], loop, initialize=initialize, close=close, session_valid=lambda: True
    )
    publishing, release, admitted = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def publish(record):
        assert record.sequence == 0
        publishing.set()
        await release.wait()

    first = owner if first_via_owner else loop
    second = loop if first_via_owner else owner

    async def submit_first():
        first.request_reconfiguration(
            () if noop else (PollingOverride("rpm", priority=Priority.HIGH),)
        )
        admitted.set()

    async def submit_second():
        await admitted.wait()
        with pytest.raises(RuntimeError):
            second.request_reconfiguration((PollingOverride("coolant", enabled=True),))

    running = asyncio.create_task(owner.run(publish))
    try:
        await asyncio.wait_for(publishing.wait(), TIMEOUT)
        await asyncio.wait_for(asyncio.gather(submit_first(), submit_second()), TIMEOUT)
        before = owner.configuration_snapshot()
        assert before == loop.configuration_snapshot()
        assert before.pending and before.revision == 0
        assert f[3].await_count == 1
        assert owner.snapshot().state is SessionState.RUNNING
        release.set()
        assert await waiter.next_entry() == 100 * MS
        after = owner.configuration_snapshot()
        assert not after.pending and after.revision == int(not noop)
        assert after.tasks[0].parameter.definition.priority is (
            Priority.CRITICAL if noop else Priority.HIGH
        )
        assert len(after.tasks) == 1
        owner.request_stop()
        await asyncio.wait_for(running, TIMEOUT)
        assert owner.snapshot().state is SessionState.STOPPED
        initialize.assert_awaited_once()
        close.assert_awaited_once()
        f[3].assert_awaited_once_with(12)
    finally:
        release.set()
        await cancel_and_join(running)


@pytest.mark.asyncio
async def test_owner_cancel_keeps_applied_revision_and_clears_next_pending_before_cleanup():
    f = fixture()
    loop = make_loop(f)
    second_record, cleaning, release_cleanup = (
        asyncio.Event(),
        asyncio.Event(),
        asyncio.Event(),
    )
    records, closed = [], []

    async def close():
        closed.append(True)
        assert owner.snapshot().state is SessionState.STOPPING
        assert owner.configuration_snapshot().revision == 1
        assert not owner.configuration_snapshot().pending
        with pytest.raises(RuntimeError):
            owner.request_reconfiguration(())
        with pytest.raises(RuntimeError):
            loop.request_reconfiguration(())
        cleaning.set()
        await release_cleanup.wait()

    owner = DiagnosticSessionOwner(
        f[0],
        f[1],
        loop,
        initialize=AsyncMock(),
        close=close,
        session_valid=lambda: True,
    )

    async def publish(record):
        records.append(record)
        if record.sequence == 0:
            owner.request_reconfiguration(
                (
                    PollingOverride("rpm", enabled=False),
                    PollingOverride("coolant", enabled=True),
                )
            )
        else:
            assert owner.configuration_snapshot().revision == 1
            owner.request_reconfiguration((PollingOverride("load", enabled=True),))
            second_record.set()
            await asyncio.Future()

    running = asyncio.create_task(owner.run(publish))
    try:
        await asyncio.wait_for(second_record.wait(), TIMEOUT)
        assert owner.configuration_snapshot().pending
        running.cancel()
        await asyncio.wait_for(cleaning.wait(), TIMEOUT)
        running.cancel()  # cleanup remains shielded against a repeated cancellation.
        await asyncio.sleep(0)
        assert not running.done()
        release_cleanup.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(running, TIMEOUT)
        state = owner.configuration_snapshot()
        assert state.revision == 1 and not state.pending
        assert [t.parameter.definition.id for t in state.tasks] == ["coolant"]
        assert [r.sequence for r in records] == [0, 1]
        assert loop.next_sequence == 2
        assert f[3].await_args_list == [call(12), call(5)]
        assert owner.snapshot().state is SessionState.STOPPED and closed == [True]
    finally:
        release_cleanup.set()
        await cancel_and_join(running)


@pytest.mark.asyncio
@pytest.mark.parametrize("aged", [False, True])
async def test_priority_and_aging_after_runtime_update(aged):
    f = fixture()
    _, clock, _, read, _, tasks = f
    rpm = replace(tasks[0], next_due_ns=1000 * MS)
    coolant = replace(tasks[1], next_due_ns=(3500 if aged else 1000) * MS)
    waiter = ObservedWaiter()
    loop = make_loop(f, (rpm, coolant), waiter=waiter)
    records = []

    async def publish(record):
        records.append(record)
        assert loop.configuration_snapshot().revision == 1
        if record.sequence == 1:
            loop.request_stop()

    running = asyncio.create_task(loop.run_records(publish))
    try:
        assert await waiter.next_entry() == 1000 * MS
        clock.advance_ns((3500 if aged else 1000) * MS)
        loop.request_reconfiguration((PollingOverride("rpm", priority=Priority.LOW),))
        await asyncio.wait_for(running, TIMEOUT)
        # When aged, RPM is 2.5 s overdue, above the default LOW threshold.
        assert [r.parameter_id for r in records] == (
            ["rpm", "coolant"] if aged else ["coolant", "rpm"]
        )
        assert read.await_args_list == (
            [call(12), call(5)] if aged else [call(5), call(12)]
        )
        assert [r.sequence for r in records] == [0, 1]
        assert not loop.configuration_snapshot().pending
    finally:
        await cancel_and_join(running)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure", ["ssm", "obd_invalid_validity", "obd_validity_error", "callback_error"]
)
async def test_primary_failure_survives_pending_configuration(failure):
    protocol = Protocol.SSM if failure == "ssm" else Protocol.OBD
    f = fixture(protocol)
    address = 0xD9 if protocol is Protocol.SSM else 12
    alternate = "other" if protocol is Protocol.SSM else "coolant"
    loop = make_loop(f)
    primary = ElmResponseError("NO DATA")
    secondary = RuntimeError("secondary failure")
    f[3].side_effect = primary
    provider = Mock(return_value=1 if failure == "obd_invalid_validity" else True)
    if failure == "obd_validity_error":
        provider.side_effect = secondary
    records = []

    async def publish(record):
        records.append(record)
        loop.request_reconfiguration((PollingOverride(alternate, enabled=True),))
        if failure == "callback_error":
            raise secondary

    with pytest.raises(ElmResponseError) as caught:
        await asyncio.wait_for(
            loop.run_records(publish, session_valid=provider), TIMEOUT
        )
    assert caught.value is primary
    if failure == "obd_invalid_validity":
        assert isinstance(caught.value.__cause__, ValueError)
        provider.assert_called_once_with()
    elif failure == "obd_validity_error":
        assert caught.value.__cause__ is secondary
        provider.assert_called_once_with()
    else:
        provider.assert_not_called()
        if failure == "callback_error":
            assert caught.value.__cause__ is secondary
    assert len(records) == loop.next_sequence == 1
    assert isinstance(records[0], TelemetryFailure)
    assert records[0].kind is FailureKind.NO_DATA
    assert loop.configuration_snapshot().revision == 0
    assert not loop.configuration_snapshot().pending
    assert len(loop.schedule()) == 1
    f[3].assert_awaited_once_with(address)


@pytest.mark.asyncio
async def test_waiter_failure_after_admission_discards_batch():
    f = fixture()
    error = RuntimeError("waiter failure")
    entered = asyncio.Event()

    class FailingWaiter:
        async def wait(self, *, deadline_ns, clock, wake_event):
            assert deadline_ns is None
            entered.set()
            await wake_event.wait()
            raise error

    loop = make_loop(f, (), waiter=FailingWaiter())
    publish = AsyncMock()
    running = asyncio.create_task(loop.run_records(publish))
    try:
        await asyncio.wait_for(entered.wait(), TIMEOUT)
        loop.request_reconfiguration((PollingOverride("rpm", enabled=True),))
        with pytest.raises(RuntimeError) as caught:
            await asyncio.wait_for(running, TIMEOUT)
        assert caught.value is error
        state = loop.configuration_snapshot()
        assert state.revision == 0 and state.tasks == () and not state.pending
        with pytest.raises(RuntimeError):
            loop.request_reconfiguration(())
        assert loop.next_sequence == 0
        f[3].assert_not_awaited()
        publish.assert_not_awaited()
    finally:
        await cancel_and_join(running)


@pytest.mark.asyncio
async def test_invalid_catalog_default_rate_rejects_batch_without_partial_activation():
    f = fixture()
    bad = parameter("bad_rate", 5)
    bad = replace(bad, definition=replace(bad.definition, target_hz=1_000_000_001))
    catalog = ResolvedParameterCatalog((*f[4].parameters(), bad))
    waiter = ObservedWaiter()
    loop = make_loop(f, (), waiter=waiter, catalog=catalog)
    publish = AsyncMock()
    running = asyncio.create_task(loop.run_records(publish))
    try:
        assert await waiter.next_entry() is None
        before = loop.configuration_snapshot()
        with pytest.raises(ValueError):
            loop.request_reconfiguration(
                (
                    PollingOverride("rpm", enabled=True),
                    PollingOverride("bad_rate", enabled=True),
                )
            )
        assert loop.configuration_snapshot() == before
        assert not waiter.event.is_set()
        f[3].assert_not_awaited()
        publish.assert_not_awaited()
        loop.request_stop()
        await asyncio.wait_for(running, TIMEOUT)
    finally:
        await cancel_and_join(running)


@pytest.mark.asyncio
@pytest.mark.parametrize("stop", [True, False])
async def test_owner_admission_closed_during_initialization_and_cleanup(stop):
    f = fixture()
    loop = make_loop(f)
    initializing, release_init = asyncio.Event(), asyncio.Event()
    initialize_error = RuntimeError("initialization failure")
    close = AsyncMock()

    async def initialize():
        initializing.set()
        await release_init.wait()
        if not stop:
            raise initialize_error

    owner = DiagnosticSessionOwner(
        f[0], f[1], loop, initialize=initialize, close=close, session_valid=lambda: True
    )
    running = asyncio.create_task(owner.run(AsyncMock()))
    try:
        await asyncio.wait_for(initializing.wait(), TIMEOUT)
        assert owner.snapshot().state is SessionState.STARTING
        for target in (owner, loop):
            # Admission check precedes invalid batch validation.
            with pytest.raises(RuntimeError):
                target.request_reconfiguration([None])
        if stop:
            owner.request_stop()
        release_init.set()
        if stop:
            await asyncio.wait_for(running, TIMEOUT)
        else:
            with pytest.raises(RuntimeError) as caught:
                await asyncio.wait_for(running, TIMEOUT)
            assert caught.value is initialize_error
        assert owner.snapshot().state is (
            SessionState.STOPPED if stop else SessionState.FAILED
        )
        assert owner.configuration_snapshot().revision == 0
        assert not owner.configuration_snapshot().pending
        with pytest.raises(RuntimeError):
            owner.request_reconfiguration(())
        f[3].assert_not_awaited()
        close.assert_awaited_once()
    finally:
        release_init.set()
        await cancel_and_join(running)


@pytest.mark.asyncio
async def test_fatal_after_applied_revision_retains_primary_through_cleanup():
    f = fixture()
    loop = make_loop(f)
    original_read = f[3].side_effect
    primary = TimeoutError("second read failed")
    cleanup_error = RuntimeError("cleanup failed")
    close = AsyncMock(side_effect=cleanup_error)
    records = []

    async def read(address):
        if address == 5:
            raise primary
        return await original_read(address)

    f[3].side_effect = read
    owner = DiagnosticSessionOwner(
        f[0],
        f[1],
        loop,
        initialize=AsyncMock(),
        close=close,
        session_valid=lambda: True,
    )

    async def publish(record):
        records.append(record)
        if record.sequence == 0:
            owner.request_reconfiguration(
                (
                    PollingOverride("rpm", enabled=False),
                    PollingOverride("coolant", enabled=True),
                )
            )
        else:
            assert isinstance(record, TelemetryFailure)
            assert record.kind is FailureKind.TIMEOUT
            assert owner.configuration_snapshot().revision == 1
            owner.request_reconfiguration((PollingOverride("load", enabled=True),))
            owner.request_stop()

    with pytest.raises(TimeoutError) as caught:
        await asyncio.wait_for(owner.run(publish), TIMEOUT)
    assert caught.value is primary
    assert any("cleanup failed" in note for note in primary.__notes__)
    assert [r.sequence for r in records] == [0, 1]
    assert f[3].await_args_list == [call(12), call(5)]
    assert owner.snapshot().state is SessionState.FAILED
    assert owner.configuration_snapshot().revision == 1
    assert not owner.configuration_snapshot().pending
    assert [t.parameter.definition.id for t in loop.schedule()] == ["coolant"]
    assert loop.next_sequence == 2
    close.assert_awaited_once()


@pytest.mark.asyncio
async def test_graceful_stop_after_applied_revision_completes_delivery():
    f = fixture()
    loop = make_loop(f)
    entered, release = asyncio.Event(), asyncio.Event()
    close = AsyncMock()
    owner = DiagnosticSessionOwner(
        f[0],
        f[1],
        loop,
        initialize=AsyncMock(),
        close=close,
        session_valid=lambda: True,
    )
    delivered = []

    async def publish(record):
        if record.sequence == 0:
            owner.request_reconfiguration(
                (
                    PollingOverride("rpm", enabled=False),
                    PollingOverride("coolant", enabled=True),
                )
            )
        else:
            owner.request_reconfiguration((PollingOverride("load", enabled=True),))
            entered.set()
            await release.wait()
        delivered.append(record.sequence)

    running = asyncio.create_task(owner.run(publish))
    try:
        await asyncio.wait_for(entered.wait(), TIMEOUT)
        assert delivered == [0]
        assert owner.configuration_snapshot().revision == 1
        assert owner.configuration_snapshot().pending
        owner.request_stop()
        for target in (owner, loop):
            with pytest.raises(RuntimeError):
                target.request_reconfiguration(())
        release.set()
        await asyncio.wait_for(running, TIMEOUT)
        assert delivered == [0, 1]
        assert f[3].await_args_list == [call(12), call(5)]
        assert owner.snapshot().state is SessionState.STOPPED
        assert owner.configuration_snapshot().revision == 1
        assert not owner.configuration_snapshot().pending
        assert [t.parameter.definition.id for t in loop.schedule()] == ["coolant"]
        close.assert_awaited_once()
    finally:
        release.set()
        await cancel_and_join(running)


@pytest.mark.asyncio
async def test_utc_jump_does_not_affect_reconfiguration_deadlines():
    f = fixture()
    _, clock, _, read, _, tasks = f
    waiter = ObservedWaiter()
    initial = (replace(tasks[0], next_due_ns=60_000 * MS),)
    loop = make_loop(f, initial, waiter=waiter)
    running = asyncio.create_task(loop.run_records(AsyncMock()))
    try:
        await waiter.next_entry()
        loop.request_reconfiguration((PollingOverride("rpm", target_hz=5),))
        clock.set_utc(datetime(2025, 1, 1, tzinfo=UTC))
        clock.advance_ns(37 * MS)
        assert await waiter.next_entry() == 237 * MS
        state = loop.configuration_snapshot()
        assert state.revision == 1 and not state.pending
        assert state.tasks[0].next_due_ns == 237 * MS
        assert state.tasks[0].interval_ns == 200 * MS
        read.assert_not_awaited()
        loop.request_stop()
        await asyncio.wait_for(running, TIMEOUT)
    finally:
        await cancel_and_join(running)
