from dataclasses import FrozenInstanceError, fields, replace
from datetime import timedelta, timezone

import pytest
from test_telemetry_quality import STAMP, failure

from subaru_mcp.registry.model import Protocol
from subaru_mcp.telemetry.clock import ManualClock, finish_request, start_request
from subaru_mcp.telemetry.quality import DataQuality, FailureKind, quality_of


def test_all_fields_frozen():
    record = failure()
    for field in fields(record):
        with pytest.raises(FrozenInstanceError):
            setattr(record, field.name, getattr(record, field.name))


@pytest.mark.parametrize("kind", list(FailureKind))
def test_evidence_does_not_change_quality(kind):
    record = failure(kind=kind)
    assert quality_of(replace(record, raw=b"\xff")) is quality_of(record)


def test_protocol_switch_requires_matching_evidence():
    record = failure(raw=b"\xff")
    with pytest.raises(ValueError):
        replace(record, protocol=Protocol.OBD)
    assert replace(record, protocol=Protocol.OBD, raw=("?",)).raw == ("?",)


def test_clock_completion_after_utc_correction():
    clock = ManualClock(utc_start=STAMP)
    started = start_request(clock)
    clock.advance_ns(1234)
    clock.set_utc(STAMP - timedelta(seconds=1))
    timing = finish_request(clock, started)
    record = failure(
        timestamp_utc=timing.timestamp_utc,
        monotonic_ns=timing.monotonic_ns,
        latency_ns=timing.latency_ns,
        kind=FailureKind.TIMEOUT,
    )
    assert record.timestamp_utc < STAMP
    assert record.latency_ns == 1234
    assert quality_of(record) is DataQuality.ERROR


def test_preserve_metadata():
    stamp = STAMP.astimezone(timezone(timedelta(0), "named UTC"))
    record = failure(timestamp_utc=stamp, session_id=" session ", reason=" error ")
    assert record.timestamp_utc is stamp
    assert record.session_id == " session "
    assert record.reason == " error "
