import asyncio

import pytest

from subaru_mcp.collector.failure import can_continue, classify_failure
from subaru_mcp.elm.driver import (
    ElmCommandRejected,
    ElmError,
    ElmProtocolError,
    ElmResponseError,
)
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


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (TransportTimeout(), FailureKind.TIMEOUT),
        (TimeoutError(), FailureKind.TIMEOUT),
        (TransportDisconnected(), FailureKind.DISCONNECTED),
        (TransportError(), FailureKind.TRANSPORT_ERROR),
        (ElmResponseError("NO DATA"), FailureKind.NO_DATA),
        (ElmResponseError("STOPPED"), FailureKind.PROTOCOL_ERROR),
        (ElmResponseError("UNABLE TO CONNECT"), FailureKind.PROTOCOL_ERROR),
        (ElmResponseError("?"), FailureKind.PROTOCOL_ERROR),
        (ElmResponseError("no data"), FailureKind.PROTOCOL_ERROR),
        (ElmResponseError("NO DATA extra"), FailureKind.PROTOCOL_ERROR),
        (ElmProtocolError("NO DATA"), FailureKind.PROTOCOL_ERROR),
        (ElmCommandRejected(), FailureKind.PROTOCOL_ERROR),
        (ElmError(), FailureKind.PROTOCOL_ERROR),
        (SsmClientError(), FailureKind.PROTOCOL_ERROR),
        (SsmCodecError(), FailureKind.DECODE_ERROR),
        (RomRaiderMappingError(), FailureKind.CONVERSION_ERROR),
        (ValueError("NO DATA"), FailureKind.UNKNOWN_ERROR),
        (RuntimeError(), FailureKind.UNKNOWN_ERROR),
        (OSError(), FailureKind.UNKNOWN_ERROR),
    ],
)
def test_classification(error, expected):
    assert classify_failure(error) is expected


@pytest.mark.parametrize(
    "error",
    [None, "NO DATA", asyncio.CancelledError(), KeyboardInterrupt(), SystemExit()],
)
def test_invalid_exception(error):
    with pytest.raises(ValueError):
        classify_failure(error)


@pytest.mark.parametrize("kind", list(FailureKind))
@pytest.mark.parametrize("protocol", list(Protocol))
@pytest.mark.parametrize("session_valid", [True, False])
def test_continuation(kind, protocol, session_valid):
    expected = (
        kind is FailureKind.NO_DATA and protocol is Protocol.OBD and session_valid
    )
    assert (
        can_continue(kind, protocol=protocol, session_valid=session_valid) is expected
    )


@pytest.mark.parametrize(
    ("kind", "protocol", "valid"),
    [
        ("no_data", Protocol.OBD, True),
        (FailureKind.NO_DATA, "obd", True),
        (FailureKind.NO_DATA, Protocol.OBD, 1),
        (FailureKind.NO_DATA, Protocol.OBD, None),
    ],
)
def test_invalid_policy_inputs(kind, protocol, valid):
    with pytest.raises(ValueError):
        can_continue(kind, protocol=protocol, session_valid=valid)
