"""Quality classification and immutable failed observations."""

import re
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from subaru_mcp.registry.model import Protocol
from subaru_mcp.telemetry.clock import RequestTiming
from subaru_mcp.telemetry.model import TelemetrySample


class DataQuality(StrEnum):
    GOOD = "good"
    MISSING = "missing"
    INVALID = "invalid"
    ERROR = "error"


class FailureKind(StrEnum):
    TIMEOUT = "timeout"
    DISCONNECTED = "disconnected"
    NO_DATA = "no_data"
    PROTOCOL_ERROR = "protocol_error"
    DECODE_ERROR = "decode_error"
    CONVERSION_ERROR = "conversion_error"
    TRANSPORT_ERROR = "transport_error"
    UNKNOWN_ERROR = "unknown_error"


@dataclass(frozen=True)
class TelemetryFailure:
    session_id: str
    sequence: int
    parameter_id: str
    protocol: Protocol
    timestamp_utc: datetime
    monotonic_ns: int
    latency_ns: int
    kind: FailureKind
    reason: str
    raw: bytes | tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.session_id, str) or not self.session_id.strip():
            raise ValueError("Invalid session ID")
        if type(self.sequence) is not int or self.sequence < 0:
            raise ValueError("Invalid sequence")
        if not isinstance(self.parameter_id, str) or not re.fullmatch(
            r"[a-z][a-z0-9_]*", self.parameter_id
        ):
            raise ValueError("Invalid parameter ID")
        if not isinstance(self.protocol, Protocol):
            raise ValueError("Invalid protocol")  # noqa: TRY004
        RequestTiming(self.timestamp_utc, self.monotonic_ns, self.latency_ns)
        if not isinstance(self.kind, FailureKind):
            raise ValueError("Invalid failure kind")  # noqa: TRY004
        if not isinstance(self.reason, str) or not self.reason.strip():
            raise ValueError("Invalid reason")
        if self.raw is None:
            return
        if self.protocol is Protocol.SSM:
            if type(self.raw) is not bytes or not self.raw:
                raise ValueError("Invalid SSM raw evidence")
        elif (
            type(self.raw) is not tuple
            or not self.raw
            or any(not isinstance(line, str) or not line.strip() for line in self.raw)
        ):
            raise ValueError("Invalid OBD raw evidence")


TelemetryRecord = TelemetrySample | TelemetryFailure


def quality_of(record: TelemetryRecord) -> DataQuality:
    if isinstance(record, TelemetrySample):
        return DataQuality.GOOD
    if not isinstance(record, TelemetryFailure):
        raise ValueError("Invalid telemetry record")  # noqa: TRY004
    if record.kind is FailureKind.NO_DATA:
        return DataQuality.MISSING
    if record.kind in (
        FailureKind.PROTOCOL_ERROR,
        FailureKind.DECODE_ERROR,
        FailureKind.CONVERSION_ERROR,
    ):
        return DataQuality.INVALID
    return DataQuality.ERROR
