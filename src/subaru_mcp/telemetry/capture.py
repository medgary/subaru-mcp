"""Bounded session history and threshold-triggered telemetry windows."""

import math
import re
from collections import deque
from dataclasses import dataclass, field
from itertools import islice
from sys import maxsize
from typing import Literal

from subaru_mcp.registry.capability import CapabilityStatus
from subaru_mcp.registry.model import Protocol
from subaru_mcp.registry.resolved_catalog import ResolvedParameterCatalog
from subaru_mcp.telemetry.model import TelemetrySample
from subaru_mcp.telemetry.quality import TelemetryFailure, TelemetryRecord

RuleStatus = Literal["disabled", "unavailable", "ready"]
CloseReason = Literal["window_filled", "session_ended"]


@dataclass(frozen=True)
class CaptureLimits:
    history_capacity: int
    event_capacity: int
    before_count: int
    after_count: int

    def __post_init__(self) -> None:
        for name, value, minimum, maximum in (
            ("history_capacity", self.history_capacity, 1, maxsize),
            ("event_capacity", self.event_capacity, 1, maxsize),
            ("before_count", self.before_count, 0, self.history_capacity),
            ("after_count", self.after_count, 0, maxsize),
        ):
            if type(value) is not int or not minimum <= value <= maximum:
                raise ValueError(f"Invalid capture limit: {name}")


@dataclass(frozen=True)
class ThresholdRule:
    parameter_id: str
    unit: str
    threshold: float

    def __post_init__(self) -> None:
        if not isinstance(self.parameter_id, str) or not re.fullmatch(
            r"[a-z][a-z0-9_]*", self.parameter_id
        ):
            raise ValueError("Invalid trigger parameter ID")
        if not isinstance(self.unit, str) or not self.unit.strip():
            raise ValueError("Invalid trigger unit")
        if type(self.threshold) not in (int, float) or (
            isinstance(self.threshold, float) and not math.isfinite(self.threshold)
        ):
            raise ValueError("Trigger threshold must be finite numeric data")


@dataclass(frozen=True)
class DiagnosticEvent:
    rule: ThresholdRule
    trigger: TelemetrySample
    before: tuple[TelemetryRecord, ...]
    after: tuple[TelemetryRecord, ...]
    requested_before: int
    requested_after: int
    close_reason: CloseReason


@dataclass(frozen=True)
class CaptureSnapshot:
    history: tuple[TelemetryRecord, ...]
    events: tuple[DiagnosticEvent, ...]
    evicted_events: int
    rule_status: RuleStatus
    unavailable_reason: str | None
    finished: bool


@dataclass
class _CaptureWindow:
    rule: ThresholdRule
    trigger: TelemetrySample
    before: tuple[TelemetryRecord, ...]
    after: list[TelemetryRecord] = field(default_factory=list)


def _resolve_rule(
    rule: ThresholdRule | None, protocol: Protocol, catalog: ResolvedParameterCatalog
) -> tuple[RuleStatus, str | None]:
    if rule is None:
        return "disabled", None
    try:
        parameter = catalog.get(rule.parameter_id)
    except KeyError:
        return "unavailable", f"{rule.parameter_id} is absent from the session catalog"
    if parameter.definition.protocol is not protocol:
        return "unavailable", f"{rule.parameter_id} belongs to another protocol"
    if parameter.status is not CapabilityStatus.SUPPORTED:
        return (
            "unavailable",
            f"{rule.parameter_id}: {parameter.status} ({parameter.reason})",
        )
    if parameter.definition.unit != rule.unit:
        return (
            "unavailable",
            f"{rule.parameter_id} has a different unit in the session catalog",
        )
    return "ready", None


class DiagnosticCapture:
    """Consume publications from one diagnostic session on its event loop."""

    def __init__(
        self,
        *,
        session_id: str,
        protocol: Protocol,
        catalog: ResolvedParameterCatalog,
        limits: CaptureLimits,
        rule: ThresholdRule | None = None,
    ) -> None:
        if not isinstance(session_id, str) or not session_id.strip():
            raise ValueError("Invalid session ID")
        if not isinstance(protocol, Protocol):
            raise ValueError("Invalid protocol")  # noqa: TRY004
        if not isinstance(catalog, ResolvedParameterCatalog):
            raise ValueError("Invalid resolved catalog")  # noqa: TRY004
        if not isinstance(limits, CaptureLimits):
            raise ValueError("Invalid capture limits")  # noqa: TRY004
        if rule is not None and not isinstance(rule, ThresholdRule):
            raise ValueError("Invalid threshold rule")

        self._session_id = session_id
        self._protocol = protocol
        self._limits = limits
        self._rule_status, self._unavailable_reason = _resolve_rule(
            rule, protocol, catalog
        )
        self._active_rule = rule if self._rule_status == "ready" else None
        self._armed = True
        self._history: deque[TelemetryRecord] = deque(maxlen=limits.history_capacity)
        self._events: deque[DiagnosticEvent] = deque(maxlen=limits.event_capacity)
        self._evicted_events = 0
        self._window: _CaptureWindow | None = None
        self._next_sequence = 0
        self._last_monotonic_ns = 0
        self._finished = False

    async def on_record(self, record: TelemetryRecord) -> None:
        """Accept one original publication and update the window synchronously."""
        self._validate_record(record)
        crossing = self._observe_rule(record)
        if self._window is not None:
            # A crossing on the last after-record still belongs to this window.
            self._window.after.append(record)
            if len(self._window.after) == self._limits.after_count:
                self._close_window(self._window, "window_filled")
        elif crossing is not None:
            rule, trigger = crossing
            before = list(islice(reversed(self._history), self._limits.before_count))
            before.reverse()
            window = _CaptureWindow(rule, trigger, tuple(before))
            if self._limits.after_count == 0:
                self._close_window(window, "window_filled")
            else:
                self._window = window

        self._history.append(record)
        self._next_sequence += 1
        self._last_monotonic_ns = record.monotonic_ns

    def snapshot(self) -> CaptureSnapshot:
        """Return immutable history and completed events in stream order."""
        return CaptureSnapshot(
            history=tuple(self._history),
            events=tuple(self._events),
            evicted_events=self._evicted_events,
            rule_status=self._rule_status,
            unavailable_reason=self._unavailable_reason,
            finished=self._finished,
        )

    def latest_event(self) -> DiagnosticEvent | None:
        """Return the most recently completed event in constant time."""
        return self._events[-1] if self._events else None

    def finish(self) -> None:
        """Seal any partial window after the session owner exits."""
        if self._window is not None:
            self._close_window(self._window, "session_ended")
        self._finished = True

    def _validate_record(self, record: TelemetryRecord) -> None:
        if self._finished:
            raise RuntimeError("Diagnostic capture has finished")
        if not isinstance(record, (TelemetrySample, TelemetryFailure)):
            raise ValueError("Invalid telemetry record")  # noqa: TRY004
        if (
            record.session_id != self._session_id
            or record.protocol is not self._protocol
        ):
            raise ValueError("Record belongs to another diagnostic session")
        if record.sequence != self._next_sequence:
            raise ValueError(f"Expected telemetry sequence {self._next_sequence}")
        if record.monotonic_ns < self._last_monotonic_ns:
            raise ValueError("Telemetry monotonic time moved backwards")

    def _observe_rule(
        self, record: TelemetryRecord
    ) -> tuple[ThresholdRule, TelemetrySample] | None:
        rule = self._active_rule
        if (
            rule is None
            or not isinstance(record, TelemetrySample)
            or record.parameter_id != rule.parameter_id
            or record.unit != rule.unit
        ):
            return None
        was_armed = self._armed
        self._armed = record.value < rule.threshold
        if was_armed and not self._armed:
            return rule, record
        return None

    def _close_window(self, window: _CaptureWindow, reason: CloseReason) -> None:
        if len(self._events) == self._limits.event_capacity:
            self._evicted_events += 1
        self._events.append(
            DiagnosticEvent(
                rule=window.rule,
                trigger=window.trigger,
                before=window.before,
                after=tuple(window.after),
                requested_before=self._limits.before_count,
                requested_after=self._limits.after_count,
                close_reason=reason,
            )
        )
        self._window = None
