"""Pure diagnostic failure classification and continuation policy."""

from subaru_mcp.elm.driver import ElmError, ElmResponseError
from subaru_mcp.exceptions import (
    TransportDisconnected,
    TransportError,
    TransportTimeout,
)
from subaru_mcp.registry.mapping import RomRaiderMappingError
from subaru_mcp.registry.model import Protocol
from subaru_mcp.ssm.client import SsmClientError
from subaru_mcp.ssm.codec import SsmCodecError
from subaru_mcp.telemetry.quality import FailureKind


def classify_failure(error: Exception) -> FailureKind:
    if not isinstance(error, Exception):
        raise ValueError("Invalid diagnostic exception")  # noqa: TRY004
    if isinstance(error, (TransportTimeout, TimeoutError)):
        return FailureKind.TIMEOUT
    if isinstance(error, TransportDisconnected):
        return FailureKind.DISCONNECTED
    if isinstance(error, TransportError):
        return FailureKind.TRANSPORT_ERROR
    if isinstance(error, ElmResponseError) and str(error) == "NO DATA":
        return FailureKind.NO_DATA
    if isinstance(error, (ElmError, SsmClientError)):
        return FailureKind.PROTOCOL_ERROR
    if isinstance(error, SsmCodecError):
        return FailureKind.DECODE_ERROR
    if isinstance(error, RomRaiderMappingError):
        return FailureKind.CONVERSION_ERROR
    return FailureKind.UNKNOWN_ERROR


def can_continue(kind: FailureKind, *, protocol: Protocol, session_valid: bool) -> bool:
    if not isinstance(kind, FailureKind):
        raise ValueError("Invalid failure kind")  # noqa: TRY004
    if not isinstance(protocol, Protocol):
        raise ValueError("Invalid protocol")  # noqa: TRY004
    if type(session_valid) is not bool:
        raise ValueError("Invalid session validity")
    return kind is FailureKind.NO_DATA and protocol is Protocol.OBD and session_valid
