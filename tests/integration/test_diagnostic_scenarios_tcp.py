import pytest
from ssm_policy_fixtures_tcp import simulator_policy

from subaru_mcp.elm.driver import ElmDriver
from subaru_mcp.elm.protocol import detect_protocol
from subaru_mcp.obd.client import ObdClient
from subaru_mcp.simulator.diagnostic import DiagnosticScenario
from subaru_mcp.simulator.server import SimulatorServer
from subaru_mcp.ssm.client import SsmClient
from subaru_mcp.ssm.factory import create_ssm_transport
from subaru_mcp.transport.tcp import TcpTransport


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", ["3", "6"])
async def test_scenario_tcp(protocol: str) -> None:
    scenario = DiagnosticScenario("p0304_hot_load", protocol=protocol)
    server = SimulatorServer(scenario.adapter)
    await server.start()
    wire = TcpTransport("127.0.0.1", server.port)
    try:
        await wire.connect()
        driver = ElmDriver(wire)
        obd = ObdClient(driver)
        assert await obd.discover() == frozenset({4, 5, 12})
        scenario.advance(60)
        assert (await obd.read(12)).value == 3200
        assert (await obd.read(5)).value == 92
        assert (await obd.read(4)).value == pytest.approx(75, abs=0.2)
        client = SsmClient(
            create_ssm_transport(
                driver, await detect_protocol(driver), policy=simulator_policy()
            )
        )
        try:
            identity = await client.initialize()
            assert identity.rom_id == b"VIRT1"
            assert client.supports(byte_index=55, bit=4)
            assert (await client.read_address(0xD9)).value == 8
            scenario.reset()
            assert (await client.read_address(0xD9)).value == 0
        finally:
            await client.close()
    finally:
        await wire.close()
        await server.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", ["3", "6"])
async def test_unsupported_tcp(protocol: str) -> None:
    scenario = DiagnosticScenario("unsupported_parameter", protocol=protocol)
    server = SimulatorServer(scenario.adapter)
    await server.start()
    wire = TcpTransport("127.0.0.1", server.port)
    try:
        await wire.connect()
        driver = ElmDriver(wire)
        client = SsmClient(
            create_ssm_transport(
                driver, await detect_protocol(driver), policy=simulator_policy()
            )
        )
        try:
            await client.initialize()
            assert not client.supports(byte_index=55, bit=4)
            for bit in (5, 6, 7):
                assert client.supports(byte_index=55, bit=bit)
            assert (await client.read_address(0xD8)).value == 0
        finally:
            await client.close()
    finally:
        await wire.close()
        await server.close()
