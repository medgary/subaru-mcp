"""Pure mapping of diagnostic observations to telemetry records."""

from subaru_mcp.obd.client import ObdReading
from subaru_mcp.registry.mapping import convert_u8
from subaru_mcp.registry.model import ParameterDefinition, Protocol
from subaru_mcp.ssm.client import SsmReading
from subaru_mcp.telemetry.clock import RequestTiming
from subaru_mcp.telemetry.model import TelemetrySample
from subaru_mcp.telemetry.quality import FailureKind, TelemetryFailure


def map_reading(
    definition: ParameterDefinition,
    reading: ObdReading | SsmReading,
    timing: RequestTiming,
    *,
    session_id: str,
    sequence: int,
) -> TelemetrySample:
    _validate_context(definition, timing)
    if isinstance(reading, ObdReading) and definition.protocol is Protocol.OBD:
        if type(reading.pid) is not int or reading.pid != definition.address:
            raise ValueError("PID mismatch")
        value = reading.value
    elif isinstance(reading, SsmReading) and definition.protocol is Protocol.SSM:
        if type(reading.address) is not int or reading.address != definition.address:
            raise ValueError("Address mismatch")
        if definition.byte_length != 1:
            raise ValueError("Only single-byte SSM readings are supported")
        value = convert_u8(definition.conversion, reading.value)
    else:
        raise ValueError("Reading and protocol mismatch")
    return TelemetrySample(
        session_id=session_id,
        sequence=sequence,
        parameter_id=definition.id,
        protocol=definition.protocol,
        timestamp_utc=timing.timestamp_utc,
        monotonic_ns=timing.monotonic_ns,
        latency_ns=timing.latency_ns,
        value=value,
        unit=definition.unit,
        raw=reading.raw,
    )


def map_failure(
    definition: ParameterDefinition,
    timing: RequestTiming,
    *,
    session_id: str,
    sequence: int,
    kind: FailureKind,
    reason: str,
    raw: bytes | tuple[str, ...] | None = None,
) -> TelemetryFailure:
    _validate_context(definition, timing)
    return TelemetryFailure(
        session_id=session_id,
        sequence=sequence,
        parameter_id=definition.id,
        protocol=definition.protocol,
        timestamp_utc=timing.timestamp_utc,
        monotonic_ns=timing.monotonic_ns,
        latency_ns=timing.latency_ns,
        kind=kind,
        reason=reason,
        raw=raw,
    )


def _validate_context(definition: ParameterDefinition, timing: RequestTiming) -> None:
    if not isinstance(definition, ParameterDefinition):
        raise ValueError("Invalid parameter definition")  # noqa: TRY004
    if not isinstance(timing, RequestTiming):
        raise ValueError("Invalid request timing")  # noqa: TRY004
