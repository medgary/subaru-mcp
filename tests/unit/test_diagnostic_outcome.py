import asyncio
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime

import pytest

from subaru_mcp.collector.outcome import DiagnosticOutcome
from subaru_mcp.registry.model import Protocol
from subaru_mcp.telemetry.model import TelemetrySample
from subaru_mcp.telemetry.quality import FailureKind, TelemetryFailure

NOW = datetime(2026, 1, 1, tzinfo=UTC)
SAMPLE = TelemetrySample(
    "s", 0, "rpm", Protocol.OBD, NOW, 10, 5, 0, "rpm", ("410C0000",)
)
FAILURE = TelemetryFailure(
    "s", 0, "rpm", Protocol.OBD, NOW, 10, 5, FailureKind.TIMEOUT, "timeout"
)


@pytest.mark.parametrize("record,error", [(SAMPLE, None), (FAILURE, TimeoutError())])
def test_valid_outcome(record, error):
    outcome = DiagnosticOutcome(record, error)
    assert outcome.record is record
    assert outcome.error is error
    with pytest.raises(FrozenInstanceError):
        outcome.error = None


@pytest.mark.parametrize(
    "record,error",
    [
        (SAMPLE, ValueError()),
        (FAILURE, None),
        (FAILURE, asyncio.CancelledError()),
        (FAILURE, "error"),
        (None, None),
        (object(), RuntimeError()),
    ],
)
def test_invalid_outcome(record, error):
    with pytest.raises(ValueError):
        DiagnosticOutcome(record, error)
