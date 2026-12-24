"""Immutable successful diagnostic observations."""

import math
import re
from dataclasses import dataclass
from datetime import datetime, timedelta

from subaru_mcp.registry.model import Protocol


@dataclass(frozen=True)
class TelemetrySample:
    session_id: str
    sequence: int
    parameter_id: str
    protocol: Protocol
    timestamp_utc: datetime
    monotonic_ns: int
    latency_ns: int
    value: float
    unit: str
    raw: bytes | tuple[str, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.session_id, str) or not self.session_id.strip():
            raise ValueError("Invalid session ID")
        if not isinstance(self.parameter_id, str) or not re.fullmatch(
            r"[a-z][a-z0-9_]*", self.parameter_id
        ):
            raise ValueError("Invalid parameter ID")
        if not isinstance(self.protocol, Protocol):
            raise ValueError("Invalid protocol")  # noqa: TRY004
        if not isinstance(
            self.timestamp_utc, datetime
        ) or self.timestamp_utc.utcoffset() != timedelta(0):
            raise ValueError("Timestamp must have zero UTC offset")
        for name, number in (
            ("sequence", self.sequence),
            ("monotonic_ns", self.monotonic_ns),
            ("latency_ns", self.latency_ns),
        ):
            if type(number) is not int or number < 0:
                raise ValueError(f"Invalid {name}")
        if self.latency_ns > self.monotonic_ns:
            raise ValueError("Latency exceeds monotonic timestamp")
        if type(self.value) not in (int, float) or (
            isinstance(self.value, float) and not math.isfinite(self.value)
        ):
            raise ValueError("Value must be finite numeric data")
        if not isinstance(self.unit, str) or not self.unit.strip():
            raise ValueError("Invalid unit")
        if self.protocol is Protocol.SSM:
            if type(self.raw) is not bytes or not self.raw:
                raise ValueError("SSM raw response must be nonempty bytes")
        elif (
            type(self.raw) is not tuple
            or not self.raw
            or any(not isinstance(line, str) or not line.strip() for line in self.raw)
        ):
            raise ValueError(
                "OBD raw response must be a nonempty tuple of nonblank strings"
            )
