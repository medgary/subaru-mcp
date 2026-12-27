"""Clock interfaces and host-side diagnostic request timing."""

import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol


def _validate_utc(value: datetime) -> None:
    if not isinstance(value, datetime) or value.utcoffset() != timedelta(0):
        raise ValueError("timestamp must be an aware UTC datetime")


def _validate_ns(value: int) -> None:
    if type(value) is not int or value < 0:
        raise ValueError("nanoseconds must be a nonnegative integer")


class Clock(Protocol):
    def utc_now(self) -> datetime: ...

    def monotonic_ns(self) -> int: ...


class SystemClock:
    def utc_now(self) -> datetime:
        return datetime.now(UTC)

    def monotonic_ns(self) -> int:
        return time.perf_counter_ns()


class ManualClock:
    """Independent, manually advanced UTC and monotonic time scales."""

    def __init__(self, *, utc_start: datetime, monotonic_start_ns: int = 0) -> None:
        _validate_utc(utc_start)
        _validate_ns(monotonic_start_ns)
        self._utc = utc_start.astimezone(UTC)
        self._monotonic_ns = monotonic_start_ns
        self._remainder_ns = 0

    def utc_now(self) -> datetime:
        return self._utc

    def monotonic_ns(self) -> int:
        return self._monotonic_ns

    def advance_ns(self, nanoseconds: int) -> None:
        _validate_ns(nanoseconds)
        microseconds, remainder = divmod(self._remainder_ns + nanoseconds, 1000)
        try:
            timestamp = self._utc + timedelta(microseconds=microseconds)
        except OverflowError as exc:
            raise ValueError("UTC timestamp overflow") from exc
        monotonic = self._monotonic_ns + nanoseconds
        self._utc = timestamp
        self._monotonic_ns = monotonic
        self._remainder_ns = remainder

    def set_utc(self, timestamp: datetime) -> None:
        _validate_utc(timestamp)
        self._utc = timestamp.astimezone(UTC)
        self._remainder_ns = 0


@dataclass(frozen=True)
class RequestTiming:
    timestamp_utc: datetime
    monotonic_ns: int
    latency_ns: int

    def __post_init__(self) -> None:
        _validate_utc(self.timestamp_utc)
        _validate_ns(self.monotonic_ns)
        _validate_ns(self.latency_ns)
        if self.latency_ns > self.monotonic_ns:
            raise ValueError("latency exceeds monotonic timestamp")


def start_request(clock: Clock) -> int:
    started_ns = clock.monotonic_ns()
    _validate_ns(started_ns)
    return started_ns


def finish_request(clock: Clock, started_ns: int) -> RequestTiming:
    _validate_ns(started_ns)
    finished_ns = clock.monotonic_ns()
    _validate_ns(finished_ns)
    if finished_ns < started_ns:
        raise ValueError("monotonic clock moved backwards")
    return RequestTiming(clock.utc_now(), finished_ns, finished_ns - started_ns)
