"""Capability discovery across independent read-only TCP sessions."""

import pytest
from ssm_policy_fixtures_tcp import simulator_policy

from subaru_mcp.elm.driver import ElmDriver
from subaru_mcp.obd.client import ObdClient
from subaru_mcp.registry.capability import CapabilityStatus
from subaru_mcp.registry.mapping import map_romraider
from subaru_mcp.registry.model import (
    ParameterDefinition,
    ParameterRegistry,
    Priority,
    Protocol,
)
from subaru_mcp.registry.resolved_catalog import resolve_registry
from subaru_mcp.registry.romraider import parse_romraider
from subaru_mcp.simulator.diagnostic import DiagnosticScenario
from subaru_mcp.simulator.elm import VirtualElm
from subaru_mcp.simulator.server import SimulatorServer
from subaru_mcp.ssm.client import SsmClient
from subaru_mcp.ssm.factory import create_ssm_transport
from subaru_mcp.transport.tcp import TcpTransport


def registry():
    xml = b"""<logger><protocols><protocol id="SSM"><parameters>
    <parameter id="P70" name="Roughness" ecubyteindex="55" ecubit="4" target="1">
    <address>0x0000D9</address><conversions><conversion units="misfire count" expr="x"/>
    </conversions></parameter></parameters></protocol></protocols></logger>"""
    ssm = map_romraider(
        parse_romraider(xml, source="synthetic.xml"),
        selections=[("P70", "misfire count")],
    )
    return ParameterRegistry(
        (
            *ssm.definitions(),
            ParameterDefinition(
                "rpm",
                "RPM",
                "",
                Protocol.OBD,
                12,
                2,
                "rpm",
                "obd_pid",
                None,
                Priority.CRITICAL,
                10,
                "synthetic",
            ),
            ParameterDefinition(
                "baro",
                "Barometric pressure",
                "",
                Protocol.OBD,
                51,
                1,
                "kPa",
                "obd_pid",
                None,
                Priority.NORMAL,
                2,
                "synthetic",
            ),
        )
    )


class PartialElm(VirtualElm):
    def exchange(self, command: str) -> bytes:
        if command == "0120":
            return b"NO DATA\r>"
        return super().exchange(command)


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["3", "6"])
@pytest.mark.parametrize("name", ["healthy", "p0304_hot_load", "unsupported_parameter"])
async def test_mixed_catalog(code, name):
    scenario = DiagnosticScenario(name, protocol=code)
    definitions = registry()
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
        identity = await client.initialize()
        ssm_only = resolve_registry(definitions, ssm_identity=identity)
        assert ssm_only.get("rpm").status is CapabilityStatus.UNKNOWN
        assert ssm_only.get("baro").status is CapabilityStatus.UNKNOWN
        expected = name != "unsupported_parameter"
        assert (ssm_only.get("p70").status is CapabilityStatus.SUPPORTED) == expected
        if not expected:
            assert ssm_only.get("p70").status is CapabilityStatus.UNSUPPORTED
        scenario.advance(70)
        for item in ssm_only.supported():
            reading = await client.read_address(item.definition.address)
            assert reading.value == (17 if name == "p0304_hot_load" else 0)
        request = ("05" if code == "3" else "") + "A8000000D9"
        assert server.commands.count(request) == int(expected)
    finally:
        await client.close()
        await wire.close()
        await server.close()

    # Fresh adapter and connection: no SSM/OBD ownership switching.
    adapter = VirtualElm(
        scenario.ecu, protocol=code, obd={12: b"\x36\xb0", 51: b"\x64"}
    )
    server = SimulatorServer(adapter)
    await server.start()
    wire = TcpTransport("127.0.0.1", server.port)
    try:
        await wire.connect()
        driver = ElmDriver(wire)
        for command in ("ATE0", "ATL0", "ATS0"):
            await driver.command(command)
        obd = ObdClient(driver)
        evidence = await obd.discover_evidence()
        assert server.commands[3:] == ("0100", "0120")
        catalog = resolve_registry(
            definitions, ssm_identity=identity, obd_evidence=evidence
        )
        assert tuple(p.definition.id for p in catalog.supported()) == (
            ("p70", "rpm", "baro") if expected else ("rpm", "baro")
        )
        assert catalog.get("p70").definition.priority is Priority.CRITICAL
        assert catalog.get("p70").definition.target_hz == 10
        for item in catalog.parameters():
            assert item.definition is definitions.get(item.definition.id)
        for item in catalog.supported():
            if item.definition.protocol is Protocol.OBD:
                reading = await obd.read(item.definition.address)
                assert reading.value == (3500 if item.definition.id == "rpm" else 100)
        assert server.commands[3:] == ("0100", "0120", "010C", "0133")
        assert ssm_only.get("rpm").status is CapabilityStatus.UNKNOWN
        assert (
            resolve_registry(definitions, obd_evidence=evidence).get("p70").status
            is CapabilityStatus.UNKNOWN
        )
    finally:
        await wire.close()
        await server.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["3", "6"])
async def test_partial_catalog(code):
    scenario = DiagnosticScenario("healthy", protocol=code)
    server = SimulatorServer(
        PartialElm(scenario.ecu, protocol=code, obd={12: b"\x0c\x80", 51: b"\x64"})
    )
    await server.start()
    wire = TcpTransport("127.0.0.1", server.port)
    try:
        await wire.connect()
        driver = ElmDriver(wire)
        for command in ("ATE0", "ATL0", "ATS0"):
            await driver.command(command)
        obd = ObdClient(driver)
        evidence = await obd.discover_evidence()
        catalog = resolve_registry(registry(), obd_evidence=evidence)
        assert evidence.second is None
        assert catalog.get("baro").status is CapabilityStatus.UNKNOWN
        assert catalog.get("p70").status is CapabilityStatus.UNKNOWN
        assert tuple(p.definition.id for p in catalog.supported()) == ("rpm",)
        for item in catalog.supported():
            assert (await obd.read(item.definition.address)).value == 800
        assert server.commands[3:] == ("0100", "0120", "010C")
    finally:
        await wire.close()
        await server.close()
