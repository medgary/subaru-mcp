"""Safe error vocabulary and deterministic precedence for Hardware QA-02."""

from __future__ import annotations

import pytest

from subaru_mcp.elm.driver import (
    ElmCommandRejected,
    ElmProtocolError,
    ElmResponseError,
)
from subaru_mcp.exceptions import (
    TransportDisconnected,
    TransportError,
    TransportTimeout,
)
from subaru_mcp.hardware_qa02.report import safe_error_code
from subaru_mcp.registry.mapping import RomRaiderMappingError
from subaru_mcp.ssm.client import SsmClientError
from subaru_mcp.ssm.codec import SsmCodecError


@pytest.mark.parametrize(
    ("error", "phase", "expected"),
    [
        (PermissionError("denied"), "read", "permission_denied"),
        (TransportTimeout("slow"), "read", "timeout"),
        (TimeoutError(), "read", "timeout"),
        (TransportDisconnected("eof"), "read", "disconnected"),
        (TransportError("tcp"), "read", "transport_error"),
        (ElmResponseError("NO DATA"), "read", "no_data"),
        (ElmResponseError("STOPPED"), "read", "response_error"),
        (ElmCommandRejected("denied"), "read", "permission_denied"),
        (ElmCommandRejected("denied"), "adapter", "command_rejected"),
        (ElmProtocolError("bad"), "read", "invalid_reading"),
        (ElmProtocolError("bad"), "ssm_initialize", "protocol_error"),
        (SsmCodecError("bad"), "read", "invalid_reading"),
        (SsmCodecError("bad"), "ssm_initialize", "protocol_error"),
        (RomRaiderMappingError("bad"), "convert", "conversion_error"),
        (ValueError("bad"), "convert", "conversion_error"),
        (SsmClientError("closed"), "authorize", "permission_denied"),
        (SsmClientError("closed"), "read", "protocol_error"),
        (OSError("io"), "read", "io_error"),
        (RuntimeError("unexpected"), "read", "internal_error"),
    ],
)
def test_error_priority_is_stable(
    error: BaseException, phase: str, expected: str
) -> None:
    assert safe_error_code(error, phase=phase) == expected
