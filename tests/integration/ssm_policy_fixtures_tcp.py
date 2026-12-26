"""Explicit bindings for the two synthetic ECU identities used by TCP tests."""

from dataclasses import replace

from test_scheduler_acceptance import definitions

from subaru_mcp.registry.model import Capability, ParameterRegistry
from subaru_mcp.ssm.policy import SsmReadPolicy


def simulator_policy(registry=None):
    return SsmReadPolicy(
        definitions() if registry is None else registry, b"SIM", b"VIRT1"
    )


def scripted_policy():
    parameter = replace(definitions().get("c4"), capability=Capability(8, 0))
    return SsmReadPolicy(ParameterRegistry((parameter,)), b"123", b"ABCDE")
