from dataclasses import FrozenInstanceError, fields, replace
from datetime import datetime, timedelta, timezone
from sys import float_info

import pytest
from test_telemetry_sample import sample

from subaru_mcp.registry.model import Protocol


def test_all_fields_frozen() -> None:
    result = sample()
    for field in fields(result):
        with pytest.raises(FrozenInstanceError):
            setattr(result, field.name, getattr(result, field.name))


@pytest.mark.parametrize("value", [float_info.max, -float_info.max, 10**400, -0.0])
def test_numeric_boundaries(value: float) -> None:
    result = replace(sample(), value=value)
    assert result.value is value


def test_equal_latency_and_monotonic() -> None:
    result = replace(sample(), monotonic_ns=10**20, latency_ns=10**20)
    assert result.latency_ns == result.monotonic_ns


def test_named_zero_offset_preserved() -> None:
    stamp = datetime(2026, 1, 1, tzinfo=timezone(timedelta(0), "custom UTC"))
    assert replace(sample(), timestamp_utc=stamp).timestamp_utc is stamp


def test_obd_raw_preserved_verbatim() -> None:
    raw = ("41 0C 0C 80", "410C0C80")
    result = replace(sample(), protocol=Protocol.OBD, raw=raw)
    assert result.raw is raw
    assert hash(result) == hash(replace(result))


def test_ssm_raw_preserved_verbatim() -> None:
    raw = bytes.fromhex("E800FF")
    assert replace(sample(), raw=raw).raw is raw


def test_protocol_switch_requires_matching_raw() -> None:
    with pytest.raises(ValueError):
        replace(sample(), protocol=Protocol.OBD)


def test_independent_samples_and_backward_utc() -> None:
    first = sample()
    second = replace(
        first,
        sequence=1,
        monotonic_ns=101,
        timestamp_utc=first.timestamp_utc - timedelta(seconds=1),
        value=18.0,
    )
    assert first.value == 17.0
    assert second.value == 18.0
    assert second.timestamp_utc < first.timestamp_utc
    assert second.monotonic_ns > first.monotonic_ns


def test_registry_style_id_and_verbatim_labels() -> None:
    result = replace(
        sample(), parameter_id="roughness_4", session_id=" session ", unit=" count "
    )
    assert result.parameter_id == "roughness_4"
    assert result.session_id == " session "
    assert result.unit == " count "
