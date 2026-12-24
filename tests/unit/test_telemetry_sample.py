from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta, timezone

import pytest

from subaru_mcp.registry.model import Protocol
from subaru_mcp.telemetry.model import TelemetrySample


def sample() -> TelemetrySample:
    return TelemetrySample(
        session_id="session-1",
        sequence=0,
        parameter_id="p70",
        protocol=Protocol.SSM,
        timestamp_utc=datetime(2026, 1, 1, tzinfo=UTC),
        monotonic_ns=100,
        latency_ns=20,
        value=17.0,
        unit="misfire count",
        raw=b"\xe8\x11",
    )


def test_ssm_sample() -> None:
    result = sample()
    assert result.value == 17.0
    assert result.raw == b"\xe8\x11"
    assert result.sequence == 0
    assert result.latency_ns == 20


def test_obd_sample() -> None:
    raw = ("410C0C80",)
    result = replace(
        sample(),
        protocol=Protocol.OBD,
        parameter_id="rpm",
        raw=raw,
        unit="rpm",
        value=800.0,
    )
    assert result.raw is raw
    assert result.value == 800.0


def test_frozen() -> None:
    result = sample()
    with pytest.raises(FrozenInstanceError):
        result.value = 0.0


def test_equality_and_hash() -> None:
    assert sample() == sample()
    assert hash(sample()) == hash(sample())


def test_zero_timing() -> None:
    result = replace(sample(), monotonic_ns=0, latency_ns=0)
    assert result.monotonic_ns == result.latency_ns == 0


@pytest.mark.parametrize("value", [-12.5, 0, 1, 100.0])
def test_finite_values(value: float) -> None:
    assert replace(sample(), value=value).value == value


@pytest.mark.parametrize(
    ("field", "invalid"),
    [
        ("session_id", ""),
        ("session_id", "  "),
        ("session_id", None),
        ("sequence", -1),
        ("sequence", True),
        ("sequence", 1.0),
        ("parameter_id", ""),
        ("parameter_id", "P70"),
        ("parameter_id", "1rpm"),
        ("parameter_id", "rpm-speed"),
        ("parameter_id", "rpm\n"),
        ("protocol", "ssm"),
        ("protocol", None),
        ("timestamp_utc", datetime(2026, 1, 1)),
        ("timestamp_utc", datetime(2026, 1, 1, tzinfo=timezone(timedelta(hours=1)))),
        ("timestamp_utc", "2026-01-01"),
        ("monotonic_ns", -1),
        ("monotonic_ns", True),
        ("monotonic_ns", 1.0),
        ("latency_ns", -1),
        ("latency_ns", False),
        ("latency_ns", 1.0),
        ("latency_ns", 101),
        ("value", float("nan")),
        ("value", float("inf")),
        ("value", float("-inf")),
        ("value", True),
        ("value", "17"),
        ("value", None),
        ("unit", ""),
        ("unit", " "),
        ("unit", None),
        ("raw", b""),
        ("raw", bytearray(b"x")),
        ("raw", ("E811",)),
        ("raw", None),
    ],
)
def test_invalid_field(field: str, invalid: object) -> None:
    valid = sample()
    with pytest.raises(ValueError):
        replace(valid, **{field: invalid})


@pytest.mark.parametrize("raw", [b"x", (), ("",), (" ",), (1,), ["410C0000"]])
def test_invalid_obd_raw(raw: object) -> None:
    valid = sample()
    with pytest.raises(ValueError):
        replace(valid, protocol=Protocol.OBD, raw=raw)
