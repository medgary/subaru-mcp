import pytest

from subaru_mcp.collector.failure import can_continue, classify_failure
from subaru_mcp.elm.driver import ElmResponseError
from subaru_mcp.exceptions import TransportDisconnected, TransportTimeout
from subaru_mcp.registry.mapping import RomRaiderMappingError
from subaru_mcp.registry.model import Protocol
from subaru_mcp.ssm.codec import SsmCodecError
from subaru_mcp.telemetry.quality import FailureKind


class DerivedTimeout(TransportTimeout):
    pass


class DerivedDisconnect(TransportDisconnected):
    pass


class DerivedResponse(ElmResponseError):
    pass


class DerivedCodec(SsmCodecError):
    pass


class DerivedMapping(RomRaiderMappingError):
    pass


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (DerivedTimeout(), FailureKind.TIMEOUT),
        (DerivedDisconnect(), FailureKind.DISCONNECTED),
        (DerivedResponse("NO DATA"), FailureKind.NO_DATA),
        (DerivedCodec(), FailureKind.DECODE_ERROR),
        (DerivedMapping(), FailureKind.CONVERSION_ERROR),
    ],
)
def test_subclass_classification(error, expected):
    assert classify_failure(error) is expected


@pytest.mark.parametrize("message", [" NO DATA", "NO DATA ", "NO DATA\r", "NO  DATA"])
def test_no_data_requires_exact_message(message):
    assert classify_failure(ElmResponseError(message)) is FailureKind.PROTOCOL_ERROR


def test_exception_chain_and_integrity():
    error = RuntimeError("outer")
    cause = TransportTimeout("inner")
    context = ElmResponseError("NO DATA")
    error.__cause__ = cause
    error.__context__ = context
    error.add_note("diagnostic note")
    before = (error.args, error.__traceback__, error.__suppress_context__)
    for _ in range(3):
        assert classify_failure(error) is FailureKind.UNKNOWN_ERROR
    assert (error.args, error.__traceback__, error.__suppress_context__) == before
    assert error.__cause__ is cause
    assert error.__context__ is context
    assert error.__notes__ == ["diagnostic note"]


@pytest.mark.parametrize("valid", [0, "true", object()])
def test_session_validity_is_strict_boolean(valid):
    with pytest.raises(ValueError):
        can_continue(FailureKind.NO_DATA, protocol=Protocol.OBD, session_valid=valid)


def test_ssm_no_data_remains_fatal_for_derived_response():
    kind = classify_failure(DerivedResponse("NO DATA"))
    assert kind is FailureKind.NO_DATA
    assert not can_continue(kind, protocol=Protocol.SSM, session_valid=True)
