"""Read-only snapshots of resolved parameter capabilities."""

from collections.abc import Iterable
from types import MappingProxyType

from subaru_mcp.obd.evidence import ObdCapabilityEvidence
from subaru_mcp.registry.capability import CapabilityStatus, ResolvedParameter
from subaru_mcp.registry.model import ParameterRegistry, Priority, Protocol
from subaru_mcp.registry.obd_resolver import resolve_obd
from subaru_mcp.registry.ssm_resolver import resolve_ssm
from subaru_mcp.ssm.codec import EcuIdentity


class ResolvedParameterCatalog:
    def __init__(self, parameters: Iterable[ResolvedParameter] = ()) -> None:
        entries: dict[str, ResolvedParameter] = {}
        for parameter in parameters:
            if not isinstance(parameter, ResolvedParameter):
                raise ValueError("Invalid resolved parameter")  # noqa: TRY004
            parameter_id = parameter.definition.id
            if parameter_id in entries:
                raise ValueError(f"Duplicate parameter ID: {parameter_id}")
            entries[parameter_id] = parameter
        self._by_id = MappingProxyType(entries)
        self._parameters = tuple(entries.values())

    def get(self, parameter_id: str) -> ResolvedParameter:
        return self._by_id[parameter_id]

    def parameters(self) -> tuple[ResolvedParameter, ...]:
        return self._parameters

    def for_status(self, status: CapabilityStatus) -> tuple[ResolvedParameter, ...]:
        if not isinstance(status, CapabilityStatus):
            raise ValueError("Invalid capability status")  # noqa: TRY004
        return tuple(p for p in self._parameters if p.status is status)

    def for_protocol(self, protocol: Protocol) -> tuple[ResolvedParameter, ...]:
        if not isinstance(protocol, Protocol):
            raise ValueError("Invalid protocol")  # noqa: TRY004
        return tuple(p for p in self._parameters if p.definition.protocol is protocol)

    def for_priority(self, priority: Priority) -> tuple[ResolvedParameter, ...]:
        if not isinstance(priority, Priority):
            raise ValueError("Invalid priority")  # noqa: TRY004
        return tuple(p for p in self._parameters if p.definition.priority is priority)

    def supported(self) -> tuple[ResolvedParameter, ...]:
        return self.for_status(CapabilityStatus.SUPPORTED)


def resolve_registry(
    registry: ParameterRegistry,
    *,
    ssm_identity: EcuIdentity | None = None,
    obd_evidence: ObdCapabilityEvidence | None = None,
) -> ResolvedParameterCatalog:
    if not isinstance(registry, ParameterRegistry):
        raise ValueError("Invalid parameter registry")  # noqa: TRY004
    if ssm_identity is not None and not isinstance(ssm_identity, EcuIdentity):
        raise ValueError("Invalid ECU identity")
    if obd_evidence is not None and not isinstance(obd_evidence, ObdCapabilityEvidence):
        raise ValueError("Invalid OBD capability evidence")
    return ResolvedParameterCatalog(
        resolve_ssm(definition, ssm_identity)
        if definition.protocol is Protocol.SSM
        else resolve_obd(definition, obd_evidence)
        for definition in registry.definitions()
    )
