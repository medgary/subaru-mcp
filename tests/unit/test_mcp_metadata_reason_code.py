"""M05-M07: ReasonCode enum, ResolvedParameter extension, resolver integration."""

from __future__ import annotations

import pytest

from subaru_mcp.obd.evidence import ObdCapabilityEvidence
from subaru_mcp.registry.capability import (
    CapabilityStatus,
    ReasonCode,
    ResolvedParameter,
)
from subaru_mcp.registry.model import (
    Capability,
    ParameterDefinition,
    Priority,
    Protocol,
)
from subaru_mcp.registry.obd_resolver import resolve_obd
from subaru_mcp.registry.ssm_resolver import resolve_ssm
from subaru_mcp.ssm.codec import EcuIdentity


def _obd_def(pid: int = 0x0C, length: int = 2) -> ParameterDefinition:
    return ParameterDefinition(
        f"pid_{pid:02x}",
        "Parameter",
        "",
        Protocol.OBD,
        pid,
        length,
        "unit",
        "obd_pid",
        None,
        Priority.NORMAL,
        2.0,
        "synthetic",
    )


def _ssm_def() -> ParameterDefinition:
    return ParameterDefinition(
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
        10.0,
        "synthetic",
    )


# ---------------------------------------------------------------------------
# ReasonCode enum
# ---------------------------------------------------------------------------


class TestReasonCodeEnum:
    def test_all_values_present(self) -> None:
        expected = {
            "not_discovered",
            "bit_set",
            "bit_clear",
            "continuation_clear",
            "first_bitmap_unavailable",
            "second_bitmap_unavailable",
            "identity_unavailable",
            "capability_byte_unavailable",
            "reason_unavailable",
        }
        actual = {rc.value for rc in ReasonCode}
        assert actual == expected

    def test_reason_code_is_str_enum(self) -> None:
        rc = ReasonCode.BIT_SET
        assert isinstance(rc, str)
        assert rc == "bit_set"


# ---------------------------------------------------------------------------
# ResolvedParameter with reason_code
# ---------------------------------------------------------------------------


class TestResolvedParameterReasonCode:
    def test_default_reason_code(self) -> None:
        """Old three-arg constructor still works, reason_code defaults."""
        param = _obd_def()
        result = ResolvedParameter(param, CapabilityStatus.SUPPORTED, "bit set")
        assert result.reason_code is ReasonCode.REASON_UNAVAILABLE

    def test_explicit_reason_code(self) -> None:
        param = _obd_def()
        result = ResolvedParameter(
            param, CapabilityStatus.SUPPORTED, "bit set", ReasonCode.BIT_SET
        )
        assert result.reason_code is ReasonCode.BIT_SET

    def test_equality_ignores_reason_code(self) -> None:
        """compare=False: reason_code does not affect equality."""
        param = _obd_def()
        a = ResolvedParameter(param, CapabilityStatus.SUPPORTED, "same text")
        b = ResolvedParameter(
            param, CapabilityStatus.SUPPORTED, "same text", ReasonCode.BIT_SET
        )
        assert a == b

    def test_hash_unchanged(self) -> None:
        """Hash must remain stable across reason_code changes."""
        param = _obd_def()
        a = ResolvedParameter(param, CapabilityStatus.SUPPORTED, "bit set")
        b = ResolvedParameter(
            param, CapabilityStatus.SUPPORTED, "bit set", ReasonCode.BIT_CLEAR
        )
        assert hash(a) == hash(b)

    def test_reason_field_preserved(self) -> None:
        """Old reason string is still accessible."""
        param = _obd_def()
        result = ResolvedParameter(param, CapabilityStatus.SUPPORTED, "custom reason")
        assert result.reason == "custom reason"


# ---------------------------------------------------------------------------
# OBD resolver returns reason_code
# ---------------------------------------------------------------------------


class TestObdResolverReasonCode:
    @pytest.mark.parametrize(
        ("mask", "status", "code"),
        [
            (32, CapabilityStatus.SUPPORTED, ReasonCode.BIT_SET),
            (0, CapabilityStatus.UNSUPPORTED, ReasonCode.BIT_CLEAR),
        ],
    )
    def test_second_bitmap_pid_33(self, mask, status, code):
        evidence = ObdCapabilityEvidence(bytes([0, 0, 0, 1]), bytes([0, 0, mask, 0]))
        result = resolve_obd(_obd_def(0x33, length=1), evidence)
        assert (result.status, result.reason_code) == (status, code)

    def test_no_first_bitmap(self) -> None:
        evidence = ObdCapabilityEvidence()
        result = resolve_obd(_obd_def(0x0C), evidence)
        assert result.status is CapabilityStatus.UNKNOWN
        assert result.reason_code is ReasonCode.FIRST_BITMAP_UNAVAILABLE

    def test_missing_second_bitmap(self) -> None:
        evidence = ObdCapabilityEvidence(b"\x00\x10\x00\x01")
        result = resolve_obd(_obd_def(0x33, length=1), evidence)
        assert result.status is CapabilityStatus.UNKNOWN
        assert result.reason_code is ReasonCode.SECOND_BITMAP_UNAVAILABLE

    def test_continuation_clear(self) -> None:
        evidence = ObdCapabilityEvidence(b"\x00\x00\x00\xfe")
        result = resolve_obd(_obd_def(0x33, length=1), evidence)
        assert result.status is CapabilityStatus.UNSUPPORTED
        assert result.reason_code is ReasonCode.CONTINUATION_CLEAR

    def test_bit_set(self) -> None:
        # PID 0x11: index=2, offset=0, mask=0x80
        evidence = ObdCapabilityEvidence(b"\x00\x00\x80\x00")
        result = resolve_obd(_obd_def(0x11, length=1), evidence)
        assert result.status is CapabilityStatus.SUPPORTED
        assert result.reason_code is ReasonCode.BIT_SET

    def test_bit_clear(self) -> None:
        evidence = ObdCapabilityEvidence(b"\x00\x00\x00\x00")
        result = resolve_obd(_obd_def(0x11, length=1), evidence)
        assert result.status is CapabilityStatus.UNSUPPORTED
        assert result.reason_code is ReasonCode.BIT_CLEAR


# ---------------------------------------------------------------------------
# SSM resolver returns reason_code
# ---------------------------------------------------------------------------


class TestSsmResolverReasonCode:
    def test_missing_identity(self) -> None:
        result = resolve_ssm(_ssm_def(), None)
        assert result.status is CapabilityStatus.UNKNOWN
        assert result.reason_code is ReasonCode.IDENTITY_UNAVAILABLE

    def test_byte_unavailable(self) -> None:
        result = resolve_ssm(_ssm_def(), EcuIdentity(b"SIM", b"VIRT1", bytes(47)))
        assert result.status is CapabilityStatus.UNKNOWN
        assert result.reason_code is ReasonCode.CAPABILITY_BYTE_UNAVAILABLE

    def test_bit_set(self) -> None:
        caps = bytes(47) + bytes([1 << 4])
        result = resolve_ssm(_ssm_def(), EcuIdentity(b"SIM", b"VIRT1", caps))
        assert result.status is CapabilityStatus.SUPPORTED
        assert result.reason_code is ReasonCode.BIT_SET

    def test_bit_clear(self) -> None:
        caps = bytes(47) + bytes([255 ^ (1 << 4)])
        result = resolve_ssm(_ssm_def(), EcuIdentity(b"SIM", b"VIRT1", caps))
        assert result.status is CapabilityStatus.UNSUPPORTED
        assert result.reason_code is ReasonCode.BIT_CLEAR
