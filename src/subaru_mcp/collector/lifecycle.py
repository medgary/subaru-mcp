"""Synchronous diagnostic session lifecycle."""

from dataclasses import replace

from subaru_mcp.collector.model import SessionConfig, SessionSnapshot, SessionState
from subaru_mcp.telemetry.clock import Clock


class SessionLifecycleError(RuntimeError):
    """Invalid diagnostic session lifecycle operation."""


class SessionLifecycle:
    def __init__(self, config: SessionConfig, clock: Clock) -> None:
        if not isinstance(config, SessionConfig):
            raise ValueError("Invalid session configuration")  # noqa: TRY004
        if not callable(getattr(clock, "utc_now", None)) or not callable(
            getattr(clock, "monotonic_ns", None)
        ):
            raise ValueError("Invalid clock")  # noqa: TRY004
        self._clock = clock
        self._snapshot = SessionSnapshot(
            config.session_id, config.protocol, SessionState.CREATED
        )

    def snapshot(self) -> SessionSnapshot:
        return self._snapshot

    def _require(self, *allowed: SessionState) -> None:
        if self._snapshot.state not in allowed:
            raise SessionLifecycleError(
                f"Invalid operation in {self._snapshot.state.value}"
            )

    def begin_start(self) -> SessionSnapshot:
        self._require(SessionState.CREATED)
        self._snapshot = replace(
            self._snapshot,
            state=SessionState.STARTING,
            started_at=self._clock.utc_now(),
        )
        return self._snapshot

    def mark_running(self) -> SessionSnapshot:
        self._require(SessionState.STARTING)
        self._snapshot = replace(self._snapshot, state=SessionState.RUNNING)
        return self._snapshot

    def begin_stop(self) -> SessionSnapshot:
        self._require(SessionState.STARTING, SessionState.RUNNING)
        self._snapshot = replace(self._snapshot, state=SessionState.STOPPING)
        return self._snapshot

    def mark_stopped(self) -> SessionSnapshot:
        self._require(SessionState.STOPPING)
        self._snapshot = replace(
            self._snapshot,
            state=SessionState.STOPPED,
            finished_at=self._clock.utc_now(),
        )
        return self._snapshot

    def fail(self, reason: str) -> SessionSnapshot:
        self._require(
            SessionState.STARTING, SessionState.RUNNING, SessionState.STOPPING
        )
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("Failure reason must be nonblank")
        self._snapshot = replace(
            self._snapshot,
            state=SessionState.FAILED,
            finished_at=self._clock.utc_now(),
            failure_reason=reason,
        )
        return self._snapshot
