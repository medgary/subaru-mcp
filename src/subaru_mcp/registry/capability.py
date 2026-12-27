"""Capability resolution data contracts."""

from dataclasses import dataclass, field
from enum import StrEnum

from subaru_mcp.registry.model import ParameterDefinition


class CapabilityStatus(StrEnum):
    SUPPORTED = "supported"
    UNSUPPORTED = "unsupported"
    UNKNOWN = "unknown"


class ReasonCode(StrEnum):
    """Structured reason for a parameter's capability status."""

    NOT_DISCOVERED = "not_discovered"
    BIT_SET = "bit_set"
    BIT_CLEAR = "bit_clear"
    CONTINUATION_CLEAR = "continuation_clear"
    FIRST_BITMAP_UNAVAILABLE = "first_bitmap_unavailable"
    SECOND_BITMAP_UNAVAILABLE = "second_bitmap_unavailable"
    IDENTITY_UNAVAILABLE = "identity_unavailable"
    CAPABILITY_BYTE_UNAVAILABLE = "capability_byte_unavailable"
    REASON_UNAVAILABLE = "reason_unavailable"


@dataclass(frozen=True)
class ResolvedParameter:
    definition: ParameterDefinition
    status: CapabilityStatus
    reason: str
    reason_code: ReasonCode = field(
        default=ReasonCode.REASON_UNAVAILABLE,
        compare=False,
    )

    def __post_init__(self) -> None:
        if not isinstance(self.definition, ParameterDefinition):
            raise ValueError("Invalid parameter definition")  # noqa: TRY004
        if not isinstance(self.status, CapabilityStatus):
            raise ValueError("Invalid capability status")  # noqa: TRY004
        if not isinstance(self.reason, str) or not self.reason.strip():
            raise ValueError("Reason must be a nonblank string")
        if not isinstance(self.reason_code, ReasonCode):
            raise ValueError("Invalid reason code")  # noqa: TRY004
