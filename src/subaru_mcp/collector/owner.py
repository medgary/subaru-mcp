"""One-shot owner of diagnostic session resources."""

import asyncio
from collections.abc import Awaitable, Callable

from subaru_mcp.collector.lifecycle import SessionLifecycle
from subaru_mcp.collector.loop import TelemetryCollectionLoop
from subaru_mcp.collector.model import (
    RuntimeConfigurationSnapshot,
    SessionConfig,
    SessionSnapshot,
    SessionState,
)
from subaru_mcp.scheduler.configuration import PollingOverride
from subaru_mcp.telemetry.clock import Clock
from subaru_mcp.telemetry.quality import TelemetryRecord


class DiagnosticSessionOwner:
    def __init__(
        self,
        config: SessionConfig,
        clock: Clock,
        loop: TelemetryCollectionLoop,
        *,
        initialize: Callable[[], Awaitable[None]],
        close: Callable[[], Awaitable[None]],
        session_valid: Callable[[], bool],
    ) -> None:
        if not isinstance(loop, TelemetryCollectionLoop):
            raise ValueError("Invalid collection loop")  # noqa: TRY004
        if loop.config != config or loop.clock is not clock:
            raise ValueError("Collection loop configuration or clock mismatch")
        if not all(
            callable(callback) for callback in (initialize, close, session_valid)
        ):
            raise ValueError("Invalid resource callback")
        self._lifecycle = SessionLifecycle(config, clock)
        self._loop = loop
        self._initialize = initialize
        self._close = close
        self._session_valid = session_valid
        self._started = False
        self._stop = False

    def snapshot(self) -> SessionSnapshot:
        return self._lifecycle.snapshot()

    def configuration_snapshot(self) -> RuntimeConfigurationSnapshot:
        """Observe the collection loop's committed runtime configuration."""
        return self._loop.configuration_snapshot()

    def request_reconfiguration(self, overrides: tuple[PollingOverride, ...]) -> None:
        """Admit configuration changes only during active collection."""
        if self._stop or self.snapshot().state is not SessionState.RUNNING:
            raise RuntimeError("Runtime polling configuration is unavailable")
        self._loop.request_reconfiguration(overrides)

    def request_stop(self) -> None:
        self._stop = True
        self._loop.request_stop()

    async def _cleanup(self) -> None:
        await self._close()

    async def run(
        self, on_record: Callable[[TelemetryRecord], Awaitable[None]]
    ) -> None:
        if self._started:
            raise RuntimeError("Session owner is one-shot")
        if not callable(on_record):
            raise ValueError("Invalid record callback")  # noqa: TRY004
        self._started = True
        primary: BaseException | None = None
        cleanup_error: BaseException | None = None
        try:
            self._lifecycle.begin_start()
            if not self._stop:
                await self._initialize()
                if not self._stop:
                    self._lifecycle.mark_running()
                    await self._loop.run_records(
                        on_record, session_valid=self._session_valid
                    )
        except BaseException as error:  # noqa: BLE001
            # Defer propagation until owned resources have been released.
            primary = error
        if self.snapshot().state in (SessionState.STARTING, SessionState.RUNNING):
            self._lifecycle.begin_stop()
        cleanup = asyncio.create_task(self._cleanup())
        while not cleanup.done():
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError as error:
                if primary is None and not cleanup.cancelled():
                    primary = error
            except BaseException:  # noqa: BLE001
                # Retrieve the original cleanup exception below.
                break
        try:
            cleanup.result()
        except BaseException as error:  # noqa: BLE001
            cleanup_error = error
            if primary is None:
                primary = error
            elif primary is not error:
                primary.add_note(f"cleanup failed: {error!r}")
        if self.snapshot().state is SessionState.STOPPING:
            try:
                if cleanup_error is not None or (
                    primary is not None
                    and not isinstance(primary, asyncio.CancelledError)
                ):
                    reason = str(primary) if primary is not None else "Cleanup failed"
                    self._lifecycle.fail(
                        reason if reason.strip() else type(primary).__name__
                    )
                else:
                    self._lifecycle.mark_stopped()
            except BaseException as error:  # noqa: BLE001
                if primary is None:
                    primary = error
                elif primary is not error:
                    primary.add_note(f"lifecycle finalization failed: {error!r}")
        if primary is not None:
            raise primary
