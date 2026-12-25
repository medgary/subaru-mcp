"""Sequential telemetry collection coordinator."""

import asyncio
from collections.abc import Awaitable, Callable

from subaru_mcp.collector.executor import DiagnosticReadingExecutor
from subaru_mcp.collector.failure import can_continue
from subaru_mcp.collector.model import SessionConfig
from subaru_mcp.collector.waiter import AsyncioCollectionWaiter, CollectionWaiter
from subaru_mcp.registry.model import Protocol
from subaru_mcp.scheduler.deadline import advance_deadline, next_wakeup_ns
from subaru_mcp.scheduler.model import PollingTask
from subaru_mcp.scheduler.overload import select_next_fair
from subaru_mcp.scheduler.selection import select_next
from subaru_mcp.telemetry.clock import Clock
from subaru_mcp.telemetry.model import TelemetrySample
from subaru_mcp.telemetry.quality import FailureKind, TelemetryFailure, TelemetryRecord


class TelemetryCollectionLoop:
    def __init__(
        self,
        config: SessionConfig,
        clock: Clock,
        executor: DiagnosticReadingExecutor,
        tasks: tuple[PollingTask, ...],
        *,
        waiter: CollectionWaiter | None = None,
    ) -> None:
        if not isinstance(config, SessionConfig):
            raise ValueError("Invalid session configuration")  # noqa: TRY004
        if not callable(getattr(clock, "utc_now", None)) or not callable(
            getattr(clock, "monotonic_ns", None)
        ):
            raise ValueError("Invalid clock")  # noqa: TRY004
        if not isinstance(executor, DiagnosticReadingExecutor):
            raise ValueError("Invalid executor")  # noqa: TRY004
        if executor.config != config or executor.clock is not clock:
            raise ValueError("Executor configuration or clock mismatch")
        if waiter is not None and not callable(getattr(waiter, "wait", None)):
            raise ValueError("Invalid waiter")
        select_next(tasks, now_ns=0)
        if any(
            task.parameter.definition.protocol is not config.protocol for task in tasks
        ):
            raise ValueError("Schedule protocol does not match session")
        self._config = config
        self._clock = clock
        self._executor = executor
        self._tasks = tasks
        self._waiter = waiter if waiter is not None else AsyncioCollectionWaiter()
        self._wake_event = asyncio.Event()
        self._started = False
        self._next_sequence = 0

    async def run(
        self, on_sample: Callable[[TelemetrySample], Awaitable[None]]
    ) -> None:
        if self._started:
            raise RuntimeError("Collection loop is one-shot")
        if not callable(on_sample):
            raise ValueError("Invalid sample callback")  # noqa: TRY004

        async def step(task: PollingTask) -> None:
            sample = await self._executor.execute(task, sequence=self._next_sequence)
            self._commit_record(task, sample)
            await on_sample(sample)

        await self._run_loop(step)

    async def run_records(
        self,
        on_record: Callable[[TelemetryRecord], Awaitable[None]],
        *,
        session_valid: Callable[[], bool] | None = None,
    ) -> None:
        if self._started:
            raise RuntimeError("Collection loop is one-shot")
        if not callable(on_record):
            raise ValueError("Invalid record callback")  # noqa: TRY004
        if session_valid is not None and not callable(session_valid):
            raise ValueError("Invalid session validity provider")

        async def step(task: PollingTask) -> None:
            outcome = await self._executor.execute_record(
                task, sequence=self._next_sequence
            )
            record = outcome.record
            self._commit_record(task, record)
            try:
                await on_record(record)
                if isinstance(record, TelemetryFailure):
                    valid = False
                    if (
                        record.kind is FailureKind.NO_DATA
                        and self._config.protocol is Protocol.OBD
                        and session_valid is not None
                    ):
                        valid = session_valid()
                    if can_continue(
                        record.kind, protocol=self._config.protocol, session_valid=valid
                    ):
                        return
            except Exception as secondary:
                if outcome.error is not None:
                    if secondary is outcome.error:
                        raise
                    raise outcome.error from secondary
                raise
            if outcome.error is not None:
                raise outcome.error

        await self._run_loop(step)

    def _commit_record(self, task: PollingTask, record: TelemetryRecord) -> None:
        updated = advance_deadline(task, completed_ns=record.monotonic_ns)
        self._tasks = tuple(updated if item is task else item for item in self._tasks)
        self._next_sequence += 1

    async def _run_loop(self, step: Callable[[PollingTask], Awaitable[None]]) -> None:
        self._started = True
        while not self._wake_event.is_set():
            now_ns = self._clock.monotonic_ns()
            task = select_next_fair(
                self._tasks, now_ns=now_ns, policy=self._config.aging_policy
            )
            if task is None:
                await self._waiter.wait(
                    deadline_ns=next_wakeup_ns(self._tasks, now_ns=now_ns),
                    clock=self._clock,
                    wake_event=self._wake_event,
                )
            else:
                await step(task)
            await asyncio.sleep(0)

    def request_stop(self) -> None:
        self._wake_event.set()

    @property
    def config(self) -> SessionConfig:
        return self._config

    @property
    def clock(self) -> Clock:
        return self._clock

    def schedule(self) -> tuple[PollingTask, ...]:
        return self._tasks

    @property
    def next_sequence(self) -> int:
        return self._next_sequence
