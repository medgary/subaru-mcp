"""One-shot group simulator. All operations are local and synchronous."""

from dataclasses import replace
from math import ceil

from subaru_mcp.elm.driver import ElmProtocolError
from subaru_mcp.ssm.codec import SsmCodecError

from .archive import Archive
from .exchange import FAULTS, MULTI, exchange
from .model import Denied, Grant, GroupCapability, GroupReadPlan, GroupResult, Value
from .plan import build, validate

__all__ = [
    "Denied",
    "Grant",
    "GroupCapability",
    "GroupReadPlan",
    "GroupResult",
    "GroupSimulator",
]


class GroupSimulator:
    """Synthetic session. No scheduler thread, retry or automatic send."""

    def __init__(self, grant: Grant | None = None) -> None:
        self._grant = Grant() if grant is None else grant
        self._issued: GroupReadPlan | None = None
        self.archive = Archive()
        self._lock = self.archive.lock
        self.counters = (0, 0, 0, 0)
        self.reason: str | None = None
        self.storage_failed = False
        self.next_ms = 0
        self._period = 0
        self._now = 0

    @property
    def closed(self) -> bool:
        return self.reason is not None or self.archive.failed

    @property
    def grant(self) -> Grant:
        return self._grant

    @property
    def remaining(self) -> int:
        return self._grant.remaining - self.counters[1]

    @property
    def missed(self) -> int:
        return len(self.archive.gaps)

    def _available(self) -> None:
        if self.closed or not self.archive.available:
            raise Denied("session unavailable")

    def _stop(self, reason: str) -> None:
        self.reason = self.reason or reason
        self._issued = None

    def stop(self, reason: str = "stop") -> None:
        with self._lock:
            if reason not in ("stop", "cancel"):
                raise Denied("invalid stop")
            self._stop(reason)

    def update(self, grant: Grant) -> None:
        with self._lock:
            self._issued = None
            if type(grant) is not Grant:
                raise Denied("invalid grant")
            if grant.revoked or grant.stopped:
                self._stop("revoked" if grant.revoked else "stop")
                return
            self._available()
            old = self._grant
            if any(
                getattr(old, k) != getattr(grant, k)
                for k in (
                    "owner",
                    "identity",
                    "catalog_version",
                    "session",
                    "generation",
                    "capability",
                )
            ):
                self._stop("context")
                return
            if (
                grant.remaining != old.remaining
                or grant.deadline_ms != old.deadline_ms
                or grant.io_ms != old.io_ms
                or grant.profile_revision < old.profile_revision
                or grant.grant_revision < old.grant_revision
            ):
                raise Denied("invalid revision")
            self._grant = grant

    def _advance(self, ms: int, reason: str) -> None:
        if self._period:
            while self.next_ms < min(ms, self.grant.deadline_ms):
                self.archive.mark_gap(self.next_ms, reason)
                self.next_ms += self._period

    def advance(self, now_ms: int) -> int:
        with self._lock:
            self._available()
            validate(self.grant)
            if type(now_ms) is not int or now_ms < self._now:
                raise Denied("time")
            self._now = now_ms
            if not self._period:
                self.next_ms = now_ms
            self._advance(now_ms, "late")
            if now_ms >= self.grant.deadline_ms:
                self._stop("deadline")
            return self.next_ms

    def skip(self) -> None:
        with self._lock:
            self._available()
            validate(self.grant)
            if self.next_ms >= self.grant.deadline_ms:
                raise Denied("deadline")
            self.archive.mark_gap(self.next_ms, "skipped")
            self.next_ms += self._period or ceil(1000 / self.grant.hz)
            self._issued = None

    def _plan(self, ids: tuple[str, ...]) -> GroupReadPlan:
        validate(self.grant)
        return build(ids, replace(self.grant, remaining=self.remaining))

    def prepare(self, ids: tuple[str, ...]) -> GroupReadPlan:
        with self._lock:
            self._available()
            self._issued = None
            self._issued = self._plan(ids)
            return self._issued

    def _begin(self, plan: GroupReadPlan, start: int, elapsed: int, fault: str) -> str:
        self._available()
        issued, self._issued = self._issued, None
        if (
            type(plan) is not GroupReadPlan
            or plan is not issued
            or self._plan(plan.ids) != plan
        ):
            raise Denied("stale plan")
        n = len(plan.addresses)
        if type(fault) is not str or fault not in FAULTS or (fault in MULTI and n < 7):
            raise Denied("invalid scenario")
        if (
            type(start) is not int
            or type(elapsed) is not int
            or min(start, elapsed) < 0
        ):
            raise Denied("time")
        if start >= self.grant.deadline_ms:
            self._stop("deadline")
            raise Denied("deadline")
        period = max(500 * n, ceil(1000 / self.grant.hz))
        if self.archive.records:
            self.next_ms = max(self.next_ms, self.archive.records[-1].start_ms + period)
        self._advance(start, "late")
        if start < self.next_ms:
            raise Denied("off schedule")
        self.archive.reserve()
        packets, addresses, ids, success = self.counters
        self.counters = (packets + 1, addresses + n, ids + len(plan.ids), success)
        self._period = period
        self.next_ms = start + self._period
        return f"{self.grant.session}:{packets + 1}"

    def send(
        self,
        plan: GroupReadPlan,
        *,
        start_ms: int = 0,
        elapsed_ms: int = 10,
        fault: str = "",
    ) -> GroupResult:
        with self._lock:
            attempt = self._begin(plan, start_ms, elapsed_ms, fault)
        # Reservation is the dispatch boundary. Stop remains available during I/O.
        try:
            result = self._exchange(plan, attempt, start_ms, elapsed_ms, fault)
            with self._lock:
                return self._record(result, fault == "disk")
        except BaseException:
            with self._lock:
                self.archive.fail()
                self._stop("interrupted")
            raise

    @staticmethod
    def _exchange(
        plan: GroupReadPlan, attempt: str, start: int, elapsed: int, fault: str
    ) -> GroupResult:
        values: tuple[Value, ...] = ()
        error = None
        if elapsed > plan.grant.io_ms or fault == "timeout":
            elapsed = plan.grant.io_ms
            fault = "timeout"
        try:
            values = exchange(plan, fault)
        except TimeoutError:
            error = "timeout"
        except EOFError:
            error = fault
        except (SsmCodecError, ElmProtocolError):
            error = "protocol"
        return GroupResult(
            plan, attempt, attempt + ":1", start, start + elapsed, values, error
        )

    def _record(self, result: GroupResult, disk: bool) -> GroupResult:
        packets, addresses, ids, success = self.counters
        self.counters = (
            packets,
            addresses,
            ids,
            success + sum(v.quality == "good" for v in result.values),
        )
        if result.error:
            self._stop(result.error)
        elif result.end_ms >= self.grant.deadline_ms:
            self._stop("deadline")
        elif self.remaining < 2:
            self._stop("budget")
        try:
            if disk:
                raise Denied("disk")
            self._now = result.end_ms
            if self.reason in (None, "deadline"):
                self._advance(result.end_ms, "busy")
            self.archive.commit(result)
        except Denied:
            self.archive.fail()
            self.storage_failed = True
            self._stop("storage")
            return replace(result, error=result.error or "storage")
        return result
