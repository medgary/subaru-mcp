from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta, timezone

import pytest

from subaru_mcp.registry.model import Protocol
from subaru_mcp.telemetry.model import TelemetrySample
from subaru_mcp.telemetry.quality import (
    DataQuality,
    FailureKind,
    TelemetryFailure,
    TelemetryRecord,
    quality_of,
)

STAMP = datetime(2026, 1, 1, tzinfo=UTC)


def failure(**changes):
    fields = {
        "session_id": "session-1",
        "sequence": 0,
        "parameter_id": "p70",
        "protocol": Protocol.SSM,
        "timestamp_utc": STAMP,
        "monotonic_ns": 100,
        "latency_ns": 10,
        "kind": FailureKind.NO_DATA,
        "reason": " No data ",
    }
    fields.update(changes)
    return TelemetryFailure(**fields)


def test_default_failure():
    record = failure()
    assert record.raw is None
    assert record.reason == " No data "
    assert not hasattr(record, "value")
    assert not hasattr(record, "unit")
    assert isinstance(record, TelemetryRecord)


def test_immutable():
    record = failure()
    assert record == failure()
    assert hash(record) == hash(failure())
    with pytest.raises(FrozenInstanceError):
        record.reason = "changed"


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        (FailureKind.TIMEOUT, DataQuality.ERROR),
        (FailureKind.DISCONNECTED, DataQuality.ERROR),
        (FailureKind.NO_DATA, DataQuality.MISSING),
        (FailureKind.PROTOCOL_ERROR, DataQuality.INVALID),
        (FailureKind.DECODE_ERROR, DataQuality.INVALID),
        (FailureKind.CONVERSION_ERROR, DataQuality.INVALID),
        (FailureKind.TRANSPORT_ERROR, DataQuality.ERROR),
        (FailureKind.UNKNOWN_ERROR, DataQuality.ERROR),
    ],
)
def test_failure_quality(kind, expected):
    assert quality_of(failure(kind=kind)) is expected


@pytest.mark.parametrize(
    "protocol,raw", [(Protocol.SSM, b"\xe8\x00"), (Protocol.OBD, ("410C0000",))]
)
def test_success_quality(protocol, raw):
    sample = TelemetrySample("s", 0, "rpm", protocol, STAMP, 0, 0, 0, "rpm", raw)
    assert isinstance(sample, TelemetryRecord)
    assert quality_of(sample) is DataQuality.GOOD


@pytest.mark.parametrize("record", [None, {}, "good", 0])
def test_invalid_record(record):
    with pytest.raises(ValueError):
        quality_of(record)


@pytest.mark.parametrize(
    "field,value",
    [
        ("session_id", ""),
        ("session_id", " "),
        ("session_id", None),
        ("sequence", -1),
        ("sequence", True),
        ("sequence", 1.0),
        ("sequence", "1"),
        ("parameter_id", ""),
        ("parameter_id", "P70"),
        ("parameter_id", "1rpm"),
        ("parameter_id", "a-b"),
        ("parameter_id", None),
        ("protocol", "ssm"),
        ("protocol", None),
        ("timestamp_utc", datetime(2026, 1, 1)),
        ("timestamp_utc", STAMP.astimezone(timezone(timedelta(hours=1)))),
        ("timestamp_utc", None),
        ("timestamp_utc", "UTC"),
        ("monotonic_ns", -1),
        ("monotonic_ns", True),
        ("monotonic_ns", 1.0),
        ("monotonic_ns", None),
        ("latency_ns", -1),
        ("latency_ns", False),
        ("latency_ns", 1.0),
        ("latency_ns", 101),
        ("latency_ns", None),
        ("kind", "no_data"),
        ("kind", None),
        ("kind", DataQuality.ERROR),
        ("reason", ""),
        ("reason", " \t"),
        ("reason", None),
        ("reason", 1),
    ],
)
def test_invalid_field(field, value):
    with pytest.raises(ValueError):
        failure(**{field: value})


@pytest.mark.parametrize(
    "protocol,raw",
    [(Protocol.SSM, b"\xff"), (Protocol.OBD, (" NO DATA ", "?")), (Protocol.OBD, None)],
)
def test_valid_raw(protocol, raw):
    assert failure(protocol=protocol, raw=raw).raw is raw


@pytest.mark.parametrize(
    "protocol,raw",
    [
        (Protocol.SSM, b""),
        (Protocol.SSM, bytearray(b"x")),
        (Protocol.SSM, ("x",)),
        (Protocol.OBD, b"x"),
        (Protocol.OBD, ()),
        (Protocol.OBD, (" ",)),
        (Protocol.OBD, (1,)),
        (Protocol.OBD, ["x"]),
    ],
)
def test_invalid_raw(protocol, raw):
    with pytest.raises(ValueError):
        failure(protocol=protocol, raw=raw)


def test_zero_timing_and_replace():
    record = failure(monotonic_ns=0, latency_ns=0)
    assert record.monotonic_ns == record.latency_ns == 0
    assert replace(record, sequence=1).sequence == 1
    assert record.sequence == 0
