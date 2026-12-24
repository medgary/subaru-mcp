"""Capability resolution data contracts."""

from dataclasses import dataclass
from enum import StrEnum

from subaru_mcp.registry.model import ParameterDefinition


class CapabilityStatus(StrEnum):
    SUPPORTED = "supported"
    UNSUPPORTED = "unsupported"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ResolvedParameter:
    definition: ParameterDefinition
    status: CapabilityStatus
    reason: str

    def __post_init__(self) -> None:
        if not isinstance(self.definition, ParameterDefinition):
            raise ValueError("Invalid parameter definition")  # noqa: TRY004
        if not isinstance(self.status, CapabilityStatus):
            raise ValueError("Invalid capability status")  # noqa: TRY004
        if not isinstance(self.reason, str) or not self.reason.strip():
            raise ValueError("Reason must be a nonblank string")
