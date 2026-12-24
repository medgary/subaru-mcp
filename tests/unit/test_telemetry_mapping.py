from dataclasses import replace
from datetime import UTC, datetime

import pytest

from subaru_mcp.obd.client import ObdReading
from subaru_mcp.registry.model import (
    Capability,
    ParameterDefinition,
    Priority,
    Protocol,
)
from subaru_mcp.ssm.client import SsmReading
from subaru_mcp.telemetry.clock import RequestTiming
from subaru_mcp.telemetry.mapper import map_failure, map_reading
from subaru_mcp.telemetry.quality import DataQuality, FailureKind, quality_of

TIMING = RequestTiming(datetime(2026, 1, 1, tzinfo=UTC), 100, 10)
SSM = ParameterDefinition(
    "p70",
    "Roughness",
    "",
    Protocol.SSM,
    0xD9,
    1,
    "count",
    "identity",
    Capability(55, 4),
    Priority.CRITICAL,
    10,
    "fixture",
)
OBD = ParameterDefinition(
    "rpm",
    "RPM",
    "",
    Protocol.OBD,
    12,
    2,
    "rpm",
    "obd_pid",
    None,
    Priority.CRITICAL,
    10,
    "fixture",
)


@pytest.mark.parametrize(
    ("definition", "reading", "expected"),
    [
        (OBD, ObdReading(12, 800.25, ("410C0C81",)), 800.25),
        (SSM, SsmReading(0xD9, 0, b"\xe8\x00"), 0),
        (SSM, SsmReading(0xD9, 17, b"\xe8\x11"), 17),
        (
            replace(SSM, conversion="percent_u8"),
            SsmReading(0xD9, 255, b"\xe8\xff"),
            100,
        ),
        (
            replace(SSM, conversion="temperature_offset_40"),
            SsmReading(0xD9, 130, b"\xe8\x82"),
            90,
        ),
        (
            replace(SSM, conversion="signed_percent_u8"),
            SsmReading(0xD9, 112, b"\xe8\x70"),
            -12.5,
        ),
    ],
)
def test_success(definition, reading, expected):
    sample = map_reading(definition, reading, TIMING, session_id="s", sequence=7)
    assert sample.value == expected
    assert sample.raw == reading.raw
    assert (sample.session_id, sample.sequence) == ("s", 7)
    assert (sample.parameter_id, sample.protocol, sample.unit) == (
        definition.id,
        definition.protocol,
        definition.unit,
    )
    assert (sample.timestamp_utc, sample.monotonic_ns, sample.latency_ns) == (
        TIMING.timestamp_utc,
        100,
        10,
    )
    assert quality_of(sample) is DataQuality.GOOD


@pytest.mark.parametrize(
    ("definition", "reading"),
    [
        (SSM, ObdReading(12, 1, ("410C0004",))),
        (OBD, SsmReading(0xD9, 1, b"\xe8\x01")),
        (OBD, ObdReading(13, 1, ("410D01",))),
        (SSM, SsmReading(0xD8, 1, b"\xe8\x01")),
        (SSM, SsmReading(0xD9, 256, b"\xe8\x00")),
        (SSM, SsmReading(0xD9, -1, b"\xe8\x00")),
        (SSM, SsmReading(0xD9, True, b"\xe8\x01")),
        (replace(SSM, byte_length=2), SsmReading(0xD9, 1, b"\xe8\x01")),
        (SSM, None),
    ],
)
def test_invalid_reading(definition, reading):
    with pytest.raises(ValueError):
        map_reading(definition, reading, TIMING, session_id="s", sequence=0)


@pytest.mark.parametrize("kind", list(FailureKind))
@pytest.mark.parametrize(
    ("definition", "raw"), [(SSM, b"\xe8"), (OBD, ("NO DATA",)), (SSM, None)]
)
def test_failure(kind, definition, raw):
    failure = map_failure(
        definition,
        TIMING,
        session_id="s",
        sequence=2,
        kind=kind,
        reason=" diagnostic failure ",
        raw=raw,
    )
    assert (failure.kind, failure.reason, failure.raw) == (
        kind,
        " diagnostic failure ",
        raw,
    )
    assert (failure.session_id, failure.sequence) == ("s", 2)
    assert (failure.parameter_id, failure.protocol) == (
        definition.id,
        definition.protocol,
    )
    assert (failure.timestamp_utc, failure.monotonic_ns, failure.latency_ns) == (
        TIMING.timestamp_utc,
        100,
        10,
    )
    assert quality_of(failure) is not DataQuality.GOOD
