"""Explicit single-byte fixtures for the 123 / ABCDE test ECU."""

from subaru_mcp.registry.model import (
    Capability,
    ParameterDefinition,
    ParameterRegistry,
    Priority,
    Protocol,
)
from subaru_mcp.ssm.policy import SsmReadPolicy


def scripted_policy(addresses=(0, 0xD8, 0xD9, 0xFFFFFF), capability=None):
    if capability is None:
        capability = Capability(8, 0)
    registry = ParameterRegistry(
        ParameterDefinition(
            f"test_{address}",
            "Test",
            "",
            Protocol.SSM,
            address,
            1,
            "count",
            "identity",
            capability,
            Priority.NORMAL,
            1,
            "synthetic",
        )
        for address in addresses
    )
    return SsmReadPolicy(registry, b"123", b"ABCDE")
