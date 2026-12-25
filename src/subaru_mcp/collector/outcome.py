"""Outcome of one diagnostic request, including its original exception."""

from dataclasses import dataclass

from subaru_mcp.telemetry.model import TelemetrySample
from subaru_mcp.telemetry.quality import TelemetryFailure, TelemetryRecord


@dataclass(frozen=True)
class DiagnosticOutcome:
    record: TelemetryRecord
    error: Exception | None = None

    def __post_init__(self) -> None:
        if isinstance(self.record, TelemetrySample):
            if self.error is not None:
                raise ValueError("Successful outcome cannot contain an exception")
        elif isinstance(self.record, TelemetryFailure):
            if not isinstance(self.error, Exception):
                raise ValueError("Failed outcome requires an exception")  # noqa: TRY004
        else:
            raise ValueError("Invalid telemetry record")  # noqa: TRY004
