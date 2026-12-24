from dataclasses import replace

import pytest
from test_telemetry_mapping import OBD, SSM, TIMING

from subaru_mcp.obd.client import ObdReading
from subaru_mcp.ssm.client import SsmReading
from subaru_mcp.telemetry.mapper import map_failure, map_reading
from subaru_mcp.telemetry.quality import FailureKind


@pytest.mark.parametrize("value", [float("nan"), float("inf"), True])
def test_invalid_obd_value(value):
    with pytest.raises(ValueError):
        map_reading(
            OBD,
            ObdReading(12, value, ("410C0000",)),
            TIMING,
            session_id="s",
            sequence=0,
        )


@pytest.mark.parametrize("raw", [b"", ("E800",), None])
def test_invalid_ssm_raw(raw):
    with pytest.raises(ValueError):
        map_reading(SSM, SsmReading(0xD9, 0, raw), TIMING, session_id="s", sequence=0)


@pytest.mark.parametrize("definition,timing", [(None, TIMING), (SSM, None)])
def test_invalid_context(definition, timing):
    with pytest.raises(ValueError):
        map_reading(
            definition,
            SsmReading(0xD9, 0, b"\xe8\x00"),
            timing,
            session_id="s",
            sequence=0,
        )
    with pytest.raises(ValueError):
        map_failure(
            definition,
            timing,
            session_id="s",
            sequence=0,
            kind=FailureKind.NO_DATA,
            reason="missing",
        )


def test_raw_not_redecoded():
    raw = ("410C0000",)
    sample = map_reading(
        OBD, ObdReading(12, 800.25, raw), TIMING, session_id="s", sequence=0
    )
    assert sample.value == 800.25
    assert sample.raw is raw


def test_definition_unit_preserved():
    definition = replace(SSM, unit="%", conversion="percent_u8")
    sample = map_reading(
        definition,
        SsmReading(0xD9, 255, b"\xe8\xff"),
        TIMING,
        session_id="s",
        sequence=0,
    )
    assert (sample.unit, sample.value) == ("%", 100)


def test_failure_wrong_raw_protocol():
    with pytest.raises(ValueError):
        map_failure(
            OBD,
            TIMING,
            session_id="s",
            sequence=0,
            kind=FailureKind.NO_DATA,
            reason="missing",
            raw=b"NO DATA",
        )


def test_failure_for_multibyte_definition():
    definition = replace(SSM, byte_length=2)
    failure = map_failure(
        definition,
        TIMING,
        session_id="s",
        sequence=0,
        kind=FailureKind.NO_DATA,
        reason="missing",
    )
    assert failure.parameter_id == definition.id
    assert failure.raw is None
