"""One simulator session. The caller owns the background task."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from subaru_mcp.collector.loop import TelemetryCollectionLoop
from subaru_mcp.collector.model import (
    RuntimeConfigurationSnapshot,
    SessionConfig,
    SessionState,
)
from subaru_mcp.collector.owner import DiagnosticSessionOwner
from subaru_mcp.recording._metadata import (
    FailureCategory,
    FailureOrigins,
    FailureTrackingExecutor,
    FailureTrackingWriter,
)
from subaru_mcp.recording._simulator import SimulatorProfile, discover
from subaru_mcp.registry.model import Protocol
from subaru_mcp.registry.resolved_catalog import ResolvedParameterCatalog
from subaru_mcp.storage._records import ArchiveStatus
from subaru_mcp.storage.recording import SessionRecorder, _settle
from subaru_mcp.telemetry.capture import DiagnosticCapture, RuleStatus
from subaru_mcp.telemetry.clock import SystemClock


@asynccontextmanager
async def _resources() -> AsyncIterator[AsyncExitStack]:
    """Cover startup failures before the session owner takes over cleanup."""
    resources = AsyncExitStack()
    try:
        yield resources
    except BaseException as primary:
        try:
            await _settle(asyncio.create_task(resources.aclose()))
        except (Exception, asyncio.CancelledError) as secondary:  # noqa: BLE001
            primary.add_note(f"Simulator cleanup failed: {secondary!r}")
        raise
    else:
        await resources.aclose()


@dataclass(frozen=True)
class RecordingStatus:
    session_id: str | None = None
    protocol: Protocol | None = None
    state: str = "idle"
    revision: int | None = None
    pending: bool = False
    committed_revision: int | None = None
    committed_polls: int = 0
    archive_status: ArchiveStatus | None = None
    error_type: str | None = None
    rule_status: RuleStatus | None = None
    failure_category: FailureCategory | None = None


class RecordingRun:
    def __init__(self, path: Path, profile: SimulatorProfile) -> None:
        self.config = SessionConfig(uuid4().hex, profile.protocol)
        self.profile = profile
        self.origins = FailureOrigins()
        self.writer = FailureTrackingWriter(path, self.origins)
        self.recorder = SessionRecorder(self.writer)
        self.owner: DiagnosticSessionOwner | None = None
        self.catalog: ResolvedParameterCatalog | None = None
        self.ready = asyncio.Event()
        self.stopping = False
        self.started = False
        self.finished = False
        self.error: Exception | None = None
        self.rule_status: RuleStatus | None = None
        self.failure_category: FailureCategory | None = None

    def status_and_config(
        self,
    ) -> tuple[RecordingStatus, RuntimeConfigurationSnapshot | None]:
        """Single consistent read of status and configuration snapshot."""
        current = self.owner.configuration_snapshot() if self.owner else None
        if self.finished:
            state = "failed" if self.error else "stopped"
        elif self.stopping or (
            self.owner
            and self.owner.snapshot().state
            in (SessionState.STOPPING, SessionState.STOPPED, SessionState.FAILED)
        ):
            state = "stopping"
        else:
            state = "running" if self.started else "starting"
        failure_category = self.failure_category if state == "failed" else None
        return (
            RecordingStatus(
                self.config.session_id,
                self.config.protocol,
                state,
                current.revision if current and self.started else None,
                current.pending if current else False,
                self.recorder.committed_revision,
                self.recorder.committed_polls,
                self.recorder.archive_status,
                type(self.error).__name__ if self.error else None,
                self.rule_status,
                failure_category,
            ),
            current,
        )

    def status(self) -> RecordingStatus:
        return self.status_and_config()[0]

    async def _initialize(self) -> None:
        self.started = True
        self.ready.set()

    async def collect(self) -> None:
        try:
            if self.stopping:
                return
            clock = SystemClock()
            async with _resources() as resources:
                try:
                    wire, executor, catalog = await discover(
                        resources, self.profile, self.config, clock
                    )
                except BaseException as error:
                    self.origins.mark(error, "discovery")
                    raise
                self.catalog = catalog
                tasks = self.profile.schedule(catalog, clock.monotonic_ns())
                loop = TelemetryCollectionLoop(
                    self.config,
                    clock,
                    FailureTrackingExecutor(executor, self.origins),
                    tasks,
                    catalog=catalog,
                    on_profile_applied=self.recorder.on_profile_applied,
                )
                capture = DiagnosticCapture(
                    session_id=self.config.session_id,
                    protocol=self.config.protocol,
                    catalog=catalog,
                    limits=self.profile.limits,
                    rule=self.profile.rule,
                )
                self.rule_status = capture.snapshot().rule_status
                self.owner = DiagnosticSessionOwner(
                    self.config,
                    clock,
                    loop,
                    initialize=self._initialize,
                    close=resources.aclose,
                    session_valid=lambda: wire.connected,
                )
                async with self.writer:
                    await self.recorder.run(self.owner, capture=capture)
        except Exception as error:  # noqa: BLE001
            # The task may finish long after the start request returned.
            self.error = error
            self.failure_category = self.origins.category_of(error)
