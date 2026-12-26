"""Per-parameter metrics over one common monotonic window."""

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from subaru_mcp.storage._records import ArchivedPoll, ArchiveStatus
from subaru_mcp.telemetry.quality import FailureKind, TelemetryFailure


@dataclass(frozen=True)
class ParameterStats:
    attempts: int
    successes: int
    failures: Mapping[FailureKind, int]
    attempt_hz: float | None
    success_hz: float | None
    p50_ns: int
    p95_ns: int
    age_ns: int | None


@dataclass(frozen=True)
class Statistics:
    archive_status: ArchiveStatus
    start_ns: int | None
    end_ns: int | None
    items: Mapping[str, ParameterStats]


@dataclass
class _Observations:
    latencies: list[int] = field(default_factory=list)
    failures: Counter[FailureKind] = field(default_factory=Counter)
    last_success: int | None = None

    def summarize(self, start: int, end: int) -> ParameterStats:
        duration = end - start
        self.latencies.sort()
        attempts = len(self.latencies)
        successes = attempts - self.failures.total()
        # Zero-based nearest rank: ceil(p * n / 100) - 1.
        return ParameterStats(
            attempts=attempts,
            successes=successes,
            failures=MappingProxyType(dict(self.failures)),
            attempt_hz=attempts * 1_000_000_000 / duration if duration else None,
            success_hz=successes * 1_000_000_000 / duration if duration else None,
            p50_ns=self.latencies[(50 * attempts - 1) // 100],
            p95_ns=self.latencies[(95 * attempts - 1) // 100],
            age_ns=None if self.last_success is None else end - self.last_success,
        )


def summarize(status: ArchiveStatus, polls: Iterable[ArchivedPoll]) -> Statistics:
    groups: defaultdict[str, _Observations] = defaultdict(_Observations)
    start = end = None
    for poll in polls:
        record = poll.record
        if start is None:
            start = poll.started_monotonic_ns
        end = record.monotonic_ns
        group = groups[record.parameter_id]
        group.latencies.append(record.latency_ns)
        if isinstance(record, TelemetryFailure):
            group.failures[record.kind] += 1
        else:
            group.last_success = end
    items = {}
    if start is not None and end is not None:
        for name, observations in groups.items():
            items[name] = observations.summarize(start, end)
    return Statistics(status, start, end, MappingProxyType(items))
