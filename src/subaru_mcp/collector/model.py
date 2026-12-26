"""Immutable collector session configuration and snapshots."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum

from subaru_mcp.registry.model import Protocol
from subaru_mcp.scheduler.model import PollingTask
from subaru_mcp.scheduler.overload import AgingPolicy


def _validate_session(session_id: str, protocol: Protocol) -> None:
    if not isinstance(session_id, str) or not session_id.strip():
        raise ValueError("Invalid session ID")
    if not isinstance(protocol, Protocol):
        raise ValueError("Invalid protocol")  # noqa: TRY004


def _validate_timestamp(timestamp: datetime | None) -> None:
    if timestamp is not None and (
        not isinstance(timestamp, datetime) or timestamp.utcoffset() != timedelta(0)
    ):
        raise ValueError("Timestamp must have zero UTC offset")


class SessionState(StrEnum):
    CREATED = "created"
    STARTING = "starting"
    RUNNING = "running"
    STOPPING = "stopping"
    STOPPED = "stopped"
    FAILED = "failed"


@dataclass(frozen=True)
class SessionConfig:
    session_id: str
    protocol: Protocol
    aging_policy: AgingPolicy = field(default_factory=AgingPolicy)

    def __post_init__(self) -> None:
        _validate_session(self.session_id, self.protocol)
        if not isinstance(self.aging_policy, AgingPolicy):
            raise ValueError("Invalid aging policy")  # noqa: TRY004


@dataclass(frozen=True)
class SessionSnapshot:
    session_id: str
    protocol: Protocol
    state: SessionState
    started_at: datetime | None = None
    finished_at: datetime | None = None
    failure_reason: str | None = None

    def __post_init__(self) -> None:
        _validate_session(self.session_id, self.protocol)
        if not isinstance(self.state, SessionState):
            raise ValueError("Invalid session state")  # noqa: TRY004
        _validate_timestamp(self.started_at)
        _validate_timestamp(self.finished_at)
        if (self.started_at is None) != (self.state is SessionState.CREATED):
            raise ValueError("Start timestamp inconsistent with session state")
        terminal = self.state in (SessionState.STOPPED, SessionState.FAILED)
        if (self.finished_at is not None) != terminal:
            raise ValueError("Finish timestamp inconsistent with session state")
        if self.state is SessionState.FAILED:
            if (
                not isinstance(self.failure_reason, str)
                or not self.failure_reason.strip()
            ):
                raise ValueError("Failed session requires a nonblank reason")
        elif self.failure_reason is not None:
            raise ValueError("Failure reason requires failed state")


@dataclass(frozen=True)
class RuntimeConfigurationSnapshot:
    """Active schedule, effective configuration revision and pending status."""

    revision: int
    tasks: tuple[PollingTask, ...]
    pending: bool


@dataclass(frozen=True)
class AppliedPollingRevision:
    """An effective profile change observed before another poll is selected."""

    session_id: str
    revision: int
    effective_from_sequence: int
    applied_monotonic_ns: int
    tasks: tuple[PollingTask, ...]
