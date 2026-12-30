"""Pure SSM capability resolution."""

from subaru_mcp.registry.capability import (
    CapabilityStatus,
    ReasonCode,
    ResolvedParameter,
)
from subaru_mcp.registry.model import Capability, ParameterDefinition, Protocol
from subaru_mcp.ssm.codec import EcuIdentity


def capability_bit(capability: Capability, capabilities: bytes) -> bool | None:
    """SSM byte numbering includes the eight-byte identity prefix."""
    index = capability.byte_index - 8
    if not 0 <= index < len(capabilities):
        return None
    return bool(capabilities[index] & (1 << capability.bit))


def resolve_ssm(
    definition: ParameterDefinition,
    identity: EcuIdentity | None,
) -> ResolvedParameter:
    """Resolve a parameter against existing ECU capability evidence."""
    if not isinstance(definition, ParameterDefinition):
        raise ValueError("Invalid parameter definition")  # noqa: TRY004
    capability = definition.capability
    if definition.protocol is not Protocol.SSM or capability is None:
        raise ValueError("Expected an SSM parameter with capability metadata")
    if identity is None:
        return ResolvedParameter(
            definition,
            CapabilityStatus.UNKNOWN,
            "ECU identity unavailable",
            ReasonCode.IDENTITY_UNAVAILABLE,
        )
    if not isinstance(identity, EcuIdentity):
        raise ValueError("Invalid ECU identity")  # noqa: TRY004
    capabilities = identity.capabilities
    if not isinstance(capabilities, bytes):
        raise ValueError("ECU capabilities must be bytes")  # noqa: TRY004
    present = capability_bit(capability, capabilities)
    label = f"Capability {capability.byte_index}:{capability.bit}"
    if present is None:
        return ResolvedParameter(
            definition,
            CapabilityStatus.UNKNOWN,
            f"{label}: byte unavailable",
            ReasonCode.CAPABILITY_BYTE_UNAVAILABLE,
        )
    if present:
        return ResolvedParameter(
            definition,
            CapabilityStatus.SUPPORTED,
            f"{label}: bit set",
            ReasonCode.BIT_SET,
        )
    return ResolvedParameter(
        definition,
        CapabilityStatus.UNSUPPORTED,
        f"{label}: bit clear",
        ReasonCode.BIT_CLEAR,
    )
