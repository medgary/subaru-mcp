"""Access-controlled simulator session service, independent of MCP."""

import asyncio
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from types import TracebackType
from typing import Self

from subaru_mcp.recording._run import RecordingRun, RecordingStatus
from subaru_mcp.recording._simulator import MAX_TASKS, SimulatorProfile, check_rates
from subaru_mcp.registry.capability import ReasonCode
from subaru_mcp.registry.model import Priority
from subaru_mcp.replay import ReplaySession
from subaru_mcp.replay._stats import Statistics
from subaru_mcp.replay.session import EventView, Page, SampleView
from subaru_mcp.scheduler.configuration import PollingOverride, reconfigure_schedule

_slot = Lock()


class BusyError(RuntimeError):
    code = "busy"

    def __init__(self) -> None:
        super().__init__(self.code)


@dataclass(frozen=True)
class Admission:
    accepted: bool
    revision: int


@dataclass(frozen=True)
class ActiveTaskSnapshot:
    parameter_id: str
    target_hz: float
    interval_ns: int
    priority: Priority


class RecordingService:
    def __init__(
        self,
        path: str | Path,
        *,
        profile: SimulatorProfile | None = None,
        permissions: frozenset[str] = frozenset(),
    ) -> None:
        if type(permissions) is not frozenset or not permissions <= {
            "control",
            "configure",
            "read",
        }:
            raise ValueError("Invalid permissions")
        self._profile = profile
        self._path = Path(path).resolve()
        self._permissions = permissions
        self._run: RecordingRun | None = None
        self._task: asyncio.Task[None] | None = None
        self._closed = False

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    def _require(self, right: str) -> None:
        if right not in self._permissions or self._profile is None or self._closed:
            raise PermissionError("forbidden")

    def _session(self, session_id: str) -> RecordingRun:
        if (
            self._run is None
            or type(session_id) is not str
            or self._run.config.session_id != session_id
        ):
            raise ValueError("wrong_session")
        return self._run

    def get_status_and_tasks(
        self,
    ) -> tuple[RecordingStatus, tuple[ActiveTaskSnapshot, ...] | None]:
        """Single consistent snapshot of status and active tasks.

        Reads the run state and configuration exactly once via
        RecordingRun.status_and_config().  active_tasks is None unless
        the observed state is exactly "running".
        """
        self._require("read")
        status, current = (
            self._run.status_and_config() if self._run else (RecordingStatus(), None)
        )
        if status.state != "running" or current is None:
            return status, None
        return status, tuple(
            ActiveTaskSnapshot(
                task.parameter.definition.id,
                task.parameter.definition.target_hz,
                task.interval_ns,
                task.parameter.definition.priority,
            )
            for task in sorted(current.tasks, key=lambda t: t.parameter.definition.id)
        )

    async def get_status(self) -> RecordingStatus:
        self._require("read")
        return self._run.status() if self._run else RecordingStatus()

    def get_extended_parameters(
        self,
    ) -> tuple[bool, list[tuple[str, str, str, ReasonCode]]]:
        """Return extended parameter info with reason_code.

        Returns (discovered, [(id, unit, status, reason_code), ...]).
        """
        self._require("read")
        assert self._profile is not None
        catalog = self._run.catalog if self._run else None
        entries: list[tuple[str, str, str, ReasonCode]] = []
        for p in self._profile.registry.for_protocol(self._profile.protocol):
            if catalog is None:
                entries.append((p.id, p.unit, "unknown", ReasonCode.NOT_DISCOVERED))
            else:
                resolved = catalog.get(p.id)
                entries.append(
                    (p.id, p.unit, resolved.status.value, resolved.reason_code)
                )
        return catalog is not None, entries

    def parameter_status(self) -> tuple[bool, list[tuple[str, str, str]]]:
        discovered, entries = self.get_extended_parameters()
        return discovered, [(name, unit, status) for name, unit, status, _ in entries]

    def control_result(self, session_id: str) -> tuple[str, str | None]:
        self._require("control")
        status = self._session(session_id).status()
        return status.state, status.archive_status

    async def start_logging(self, profile_id: str) -> str:
        self._require("control")
        profile = self._profile
        if (
            profile is None
            or type(profile_id) is not str
            or profile.profile_id != profile_id
        ):
            raise ValueError("invalid_profile")
        profile.validate()
        if not _slot.acquire(blocking=False):
            raise BusyError()
        try:
            run = RecordingRun(self._path, profile)
            task = asyncio.create_task(run.collect())
        except BaseException:
            _slot.release()
            raise
        self._run, self._task = run, task

        def release(_: asyncio.Task[None]) -> None:
            # A failed start must allow an immediate explicit retry. This callback
            # also runs if cancellation occurred before the coroutine's first step.
            _slot.release()
            run.finished = True
            run.ready.set()

        task.add_done_callback(release)
        try:
            await run.ready.wait()
        except asyncio.CancelledError:
            await self._stop(run, task)
            raise
        if not run.started:
            if run.error is not None:
                raise run.error
            raise asyncio.CancelledError
        return run.config.session_id

    def configure_logging(
        self,
        session_id: str,
        expected_revision: int,
        overrides: tuple[PollingOverride, ...],
    ) -> Admission:
        self._require("configure")
        run = self._session(session_id)
        if run.owner is None or run.catalog is None or run.status().state != "running":
            raise BusyError()
        config = run.owner.configuration_snapshot()
        if type(expected_revision) is not int or expected_revision != config.revision:
            raise ValueError("revision_conflict")
        if config.pending:
            raise BusyError()
        if type(overrides) is not tuple or not overrides:
            raise ValueError("invalid_profile")
        if len(overrides) > MAX_TASKS:
            raise ValueError("limit_exceeded")
        try:
            candidate = reconfigure_schedule(
                config.tasks,
                run.catalog,
                overrides,
                protocol=run.config.protocol,
                now_ns=0,
            )
        except ValueError as exc:
            raise ValueError("invalid_profile") from exc
        check_rates(tuple(task.parameter.definition.target_hz for task in candidate))
        run.owner.request_reconfiguration(overrides)
        return Admission(True, config.revision)

    async def stop_logging(self, session_id: str) -> str:
        self._require("control")
        run = self._session(session_id)
        assert self._task is not None
        await self._stop(run, self._task)
        return run.status().state

    async def aclose(self) -> None:
        self._closed = True
        if self._run and self._task:
            await self._stop(self._run, self._task)

    @staticmethod
    async def _stop(run: RecordingRun, task: asyncio.Task[None]) -> None:
        if not run.stopping and not task.done():
            run.stopping = True
            if run.owner:
                run.owner.request_stop()
            else:
                task.cancel()
        cancellation = None
        while not task.done():
            try:
                await asyncio.wait((task,))
            except asyncio.CancelledError as exc:
                cancellation = exc
        if not task.cancelled():
            task.result()
        if cancellation:
            raise cancellation

    def _archive(self, session_id: str) -> ReplaySession:
        self._require("read")
        run = self._session(session_id)
        if not run.finished or run.recorder.archive_status != "finalized":
            raise RuntimeError("archive_unavailable")
        return ReplaySession(self._path, session_id)

    def query_samples(
        self,
        session_id: str,
        *,
        from_sequence: int = 0,
        parameter_id: str | None = None,
        limit: int = 50,
    ) -> Page[SampleView]:
        with self._archive(session_id) as source:
            return source.query_samples(
                from_sequence=from_sequence, parameter_id=parameter_id, limit=limit
            )

    def get_events(
        self,
        session_id: str,
        *,
        from_trigger_sequence: int = 0,
        parameter_id: str | None = None,
        limit: int = 50,
    ) -> Page[EventView]:
        with self._archive(session_id) as source:
            return source.get_events(
                from_trigger_sequence=from_trigger_sequence,
                parameter_id=parameter_id,
                limit=limit,
            )

    def get_stats(
        self, session_id: str, from_sequence: int, to_sequence: int
    ) -> Statistics:
        with self._archive(session_id) as source:
            return source.get_stats(from_sequence, to_sequence)
