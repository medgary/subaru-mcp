"""Pure OBD-II capability resolution."""

from subaru_mcp.obd.evidence import ObdCapabilityEvidence
from subaru_mcp.registry.capability import CapabilityStatus, ResolvedParameter
from subaru_mcp.registry.model import ParameterDefinition, Protocol


def resolve_obd(
    definition: ParameterDefinition,
    evidence: ObdCapabilityEvidence | None,
) -> ResolvedParameter:
    """Resolve advertised support for a registered scalar PID."""
    if not isinstance(definition, ParameterDefinition):
        raise ValueError("Invalid parameter definition")  # noqa: TRY004
    if definition.protocol is not Protocol.OBD:
        raise ValueError("Expected an OBD parameter definition")
    if evidence is not None and not isinstance(evidence, ObdCapabilityEvidence):
        raise ValueError("Invalid OBD capability evidence")

    pid = definition.address
    if evidence is None or evidence.first is None:
        return ResolvedParameter(
            definition, CapabilityStatus.UNKNOWN, "First bitmap unavailable"
        )

    bitmap = evidence.first
    base = 0
    if pid > 0x20:
        if not bitmap[3] & 1:
            return ResolvedParameter(
                definition,
                CapabilityStatus.UNSUPPORTED,
                "PID 0x20 continuation bit clear",
            )
        if evidence.second is None:
            return ResolvedParameter(
                definition, CapabilityStatus.UNKNOWN, "Second bitmap unavailable"
            )
        bitmap = evidence.second
        base = 0x20

    index, offset = divmod(pid - base - 1, 8)
    present = bool(bitmap[index] & (0x80 >> offset))
    status = CapabilityStatus.SUPPORTED if present else CapabilityStatus.UNSUPPORTED
    reason = (
        f"PID 0x{pid:02X}: bit {'set' if present else 'clear'} in 01{base:02X} bitmap"
    )
    return ResolvedParameter(definition, status, reason)
