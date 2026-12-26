"""Trusted registry binding for one explicitly identified SSM ECU type."""

from collections import Counter
from dataclasses import dataclass

from subaru_mcp.registry.capability import CapabilityStatus
from subaru_mcp.registry.model import ParameterDefinition, ParameterRegistry, Protocol
from subaru_mcp.registry.ssm_resolver import resolve_ssm
from subaru_mcp.ssm.codec import EcuIdentity


@dataclass(frozen=True)
class SsmReadPolicy:
    registry: ParameterRegistry
    ssm_id: bytes
    rom_id: bytes

    def __post_init__(self) -> None:
        if not isinstance(self.registry, ParameterRegistry):
            raise TypeError("Expected a trusted parameter registry")
        if type(self.ssm_id) is not bytes or len(self.ssm_id) != 3:
            raise ValueError("Invalid SSM ID")
        if type(self.rom_id) is not bytes or len(self.rom_id) != 5:
            raise ValueError("Invalid ROM ID")

    def resolve(self, identity: EcuIdentity) -> tuple[ParameterDefinition, ...]:
        if identity.ssm_id != self.ssm_id or identity.rom_id != self.rom_id:
            return ()
        definitions = self.registry.for_protocol(Protocol.SSM)
        counts = Counter(item.address for item in definitions)
        return tuple(
            item
            for item in definitions
            if item.byte_length == 1
            and counts[item.address] == 1
            and resolve_ssm(item, identity).status is CapabilityStatus.SUPPORTED
        )
