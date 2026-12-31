"""In-memory commit and replay model. No disk or migration."""

from dataclasses import dataclass
from threading import RLock

from .model import Denied, GroupResult


class Archive:
    def __init__(self) -> None:
        self.lock = RLock()
        self._records: tuple[GroupResult, ...] = ()
        self._pending = False
        self._gaps: list[tuple[int, str]] = []
        self._failed = False
        self._final = False

    @property
    def records(self) -> tuple[GroupResult, ...]:
        with self.lock:
            return self._records

    @property
    def failed(self) -> bool:
        with self.lock:
            return self._failed

    @property
    def available(self) -> bool:
        with self.lock:
            return not (self._final or self._failed or self._pending)

    @property
    def gaps(self) -> tuple[tuple[int, str], ...]:
        with self.lock:
            return tuple(self._gaps)

    def mark_gap(self, ms: int, reason: str) -> None:
        with self.lock:
            if self._failed or self._final or (self._gaps and ms <= self._gaps[-1][0]):
                raise Denied("invalid gap")
            self._gaps.append((ms, reason))

    def reserve(self) -> None:
        with self.lock:
            if not self.available:
                raise Denied("writer unavailable")
            self._pending = True

    def commit(self, result: GroupResult) -> None:
        with self.lock:
            if not self._pending or self._failed:
                raise Denied("no reservation")
            session = result.plan.grant.session
            expected = f"{session}:{len(self._records) + 1}"
            if (
                result.attempt_id != expected
                or result.packet_id != expected + ":1"
                or (
                    self._records
                    and (
                        self._records[-1].plan.grant.session != session
                        or self._records[-1].end_ms > result.start_ms
                    )
                )
            ):
                self.fail()
                raise Denied("sequence")
            self._records += (result,)
            self._pending = False

    def fail(self) -> None:
        with self.lock:
            self._failed = True

    def append(self, result: GroupResult) -> None:
        with self.lock:
            if self._final or self._failed:
                raise Denied("writer unavailable")
            if result not in self._records:
                self.fail()
                raise Denied("packet conflict")

    def finish(self) -> None:
        with self.lock:
            if self._failed or self._pending:
                raise Denied("incomplete")
            self._final = True

    def read(self, *, allow_incomplete: bool = False) -> tuple[GroupResult, ...]:
        with self.lock:
            if (not self._final or self._failed) and allow_incomplete is not True:
                raise Denied("incomplete")
            return self.records


@dataclass(frozen=True, slots=True)
class Sample:
    key: str
    value: int
    unit: str
    epoch: str
    ms: int
    packet: str
    version: str = "v1"
    revision: int = 1
    quality: str = "good"


def difference(
    kind: str, a: Sample | None, b: Sample | None, limit_ms: int
) -> tuple[int, tuple[str, str]] | None:
    pair = {"boost": ("map", "baro", "kPa"), "avcs": ("right", "left", "degrees")}.get(
        kind
    )
    if a is None or b is None or pair != (a.key, b.key, a.unit) or a.unit != b.unit:
        return None
    if (
        any(
            v.quality != "good"
            or v.version != "v1"
            or type(v.revision) is not int
            or v.revision < 1
            for v in (a, b)
        )
        or a.revision != b.revision
    ):
        return None
    if not a.epoch or a.epoch != b.epoch or not a.packet or not b.packet:
        return None
    if (
        any(type(x) is not int for x in (a.ms, b.ms, limit_ms, a.value, b.value))
        or min(a.ms, b.ms) < 0
        or abs(a.ms - b.ms) > limit_ms
    ):
        return None
    return a.value - b.value, (a.packet, b.packet)
