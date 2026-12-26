"""Final capability acceptance: independent snapshots and negative evidence."""

import pytest
from ssm_policy_fixtures_tcp import simulator_policy
from test_capability_acceptance import PartialElm, registry

from subaru_mcp.elm.driver import ElmDriver
from subaru_mcp.obd.client import ObdClient
from subaru_mcp.registry.capability import CapabilityStatus
from subaru_mcp.registry.model import Priority
from subaru_mcp.registry.resolved_catalog import resolve_registry
from subaru_mcp.simulator.diagnostic import DiagnosticScenario
from subaru_mcp.simulator.elm import VirtualElm
from subaru_mcp.simulator.server import SimulatorServer
from subaru_mcp.ssm.client import SsmClient
from subaru_mcp.ssm.factory import create_ssm_transport
from subaru_mcp.transport.tcp import TcpTransport


class NegativeElm(VirtualElm):
    def exchange(self, command: str) -> bytes:
        if command == "0120":
            return b"412000000000\r>"
        return super().exchange(command)


async def discover(adapter):
    server = SimulatorServer(adapter)
    await server.start()
    wire = TcpTransport("127.0.0.1", server.port)
    try:
        await wire.connect()
        driver = ElmDriver(wire)
        for command in ("ATE0", "ATL0", "ATS0"):
            await driver.command(command)
        client = ObdClient(driver)
        evidence = await client.discover_evidence()
        catalog = resolve_registry(registry(), obd_evidence=evidence)
        for item in catalog.supported():
            await client.read(item.definition.address)
        return evidence, catalog, server.commands[3:]
    finally:
        await wire.close()
        await server.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["3", "6"])
async def test_obd_session_isolation(code):
    ecu = DiagnosticScenario("healthy", protocol=code).ecu
    payloads = {12: b"\x0c\x80", 51: b"\x64"}
    first, supported, commands = await discover(
        VirtualElm(ecu, protocol=code, obd=payloads)
    )
    assert commands == ("0100", "0120", "010C", "0133")
    for adapter_type, status, bitmap in (
        (NegativeElm, CapabilityStatus.UNSUPPORTED, bytes(4)),
        (PartialElm, CapabilityStatus.UNKNOWN, None),
    ):
        evidence, catalog, commands = await discover(
            adapter_type(ecu, protocol=code, obd=payloads)
        )
        assert evidence.first == first.first
        assert evidence.second == bitmap
        assert catalog.get("baro").status is status
        assert catalog.get("p70").status is CapabilityStatus.UNKNOWN
        assert commands == ("0100", "0120", "010C")
        assert supported.get("baro").status is CapabilityStatus.SUPPORTED
        assert catalog.get("baro").definition.target_hz == 2
        assert catalog.get("baro").definition.priority is Priority.NORMAL


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["3", "6"])
async def test_no_continuation(code):
    ecu = DiagnosticScenario("healthy", protocol=code).ecu
    evidence, catalog, commands = await discover(
        VirtualElm(ecu, protocol=code, obd={12: b"\x0c\x80"})
    )
    assert evidence.second is None
    assert catalog.get("baro").status is CapabilityStatus.UNSUPPORTED
    assert commands == ("0100", "010C")


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["3", "6"])
async def test_ssm_session_isolation(code):
    definitions = registry()
    snapshots = []
    for name in ("healthy", "unsupported_parameter", "healthy"):
        scenario = DiagnosticScenario(name, protocol=code)
        server = SimulatorServer(scenario.adapter)
        await server.start()
        wire = TcpTransport("127.0.0.1", server.port)
        client = SsmClient(
            create_ssm_transport(
                ElmDriver(wire), {"code": code}, policy=simulator_policy(definitions)
            )
        )
        try:
            await wire.connect()
            catalog = resolve_registry(
                definitions, ssm_identity=await client.initialize()
            )
            snapshots.append(catalog)
            for item in catalog.supported():
                assert (await client.read_address(item.definition.address)).value == 0
            request = ("05" if code == "3" else "") + "A8000000D9"
            assert server.commands.count(request) == int(name == "healthy")
            assert catalog.get("rpm").status is CapabilityStatus.UNKNOWN
            assert catalog.get("baro").status is CapabilityStatus.UNKNOWN
            assert catalog.get("p70").definition is definitions.get("p70")
        finally:
            await client.close()
            await wire.close()
            await server.close()
    assert [c.get("p70").status for c in snapshots] == [
        CapabilityStatus.SUPPORTED,
        CapabilityStatus.UNSUPPORTED,
        CapabilityStatus.SUPPORTED,
    ]


def test_no_evidence():
    definitions = registry()
    catalog = resolve_registry(definitions)
    assert not catalog.supported()
    assert catalog.for_status(CapabilityStatus.UNKNOWN) == catalog.parameters()
    assert (
        tuple(p.definition for p in catalog.parameters()) == definitions.definitions()
    )
