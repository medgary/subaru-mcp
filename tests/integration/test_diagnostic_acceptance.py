"""Cross-layer acceptance against the synthetic P0304 timeline."""

import pytest
from ssm_policy_fixtures_tcp import simulator_policy

from subaru_mcp.elm.driver import ElmDriver
from subaru_mcp.elm.protocol import detect_protocol
from subaru_mcp.obd.client import ObdClient
from subaru_mcp.probe import probe
from subaru_mcp.simulator.diagnostic import DiagnosticScenario
from subaru_mcp.simulator.server import SimulatorServer
from subaru_mcp.ssm.client import SsmClient
from subaru_mcp.ssm.factory import create_ssm_transport
from subaru_mcp.transport.tcp import TcpTransport


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", ["3", "6"])
@pytest.mark.parametrize("detect", [False, True])
async def test_probe_acceptance(protocol: str, detect: bool) -> None:
    scenario = DiagnosticScenario("healthy", protocol=protocol)
    server = SimulatorServer(scenario.adapter)
    await server.start()
    try:
        report = await probe(
            TcpTransport("127.0.0.1", server.port), detect_protocol=detect
        )
        assert report["status"] == "ok"
        expected = ("ATI", "ATE0", "ATL0", "ATS0")
        if detect:
            assert report["ecu_protocol"]["code"] == protocol
            expected += ("ATSP0", "0100", "ATDP", "ATDPN")
        else:
            assert report["ecu_protocol"] is None
        assert server.commands == expected
    finally:
        await server.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", ["3", "6"])
async def test_full_timeline(protocol: str) -> None:
    scenario = DiagnosticScenario("p0304_hot_load", protocol=protocol)
    server = SimulatorServer(scenario.adapter)
    await server.start()
    wire = TcpTransport("127.0.0.1", server.port)
    rpm = (800, 800, 850, 1500, 2200, 2800, 3200, 3500, 2800, 1500, 800)
    coolant = (65, 70, 76, 82, 87, 90, 92, 93, 93, 92, 91)
    load = (15, 15, 16, 30, 45, 65, 75, 85, 65, 30, 15)
    roughness = (0, 0, 0, 0, 0, 2, 8, 17, 21, 21, 21)
    addresses = (0xCE, 0xCF, 0xD8, 0xD9)
    try:
        await wire.connect()
        driver = ElmDriver(wire)
        obd = ObdClient(driver)
        assert await obd.discover() == frozenset({4, 5, 12})
        for index, (r, c, l) in enumerate(zip(rpm, coolant, load, strict=True)):
            if index:
                scenario.advance(10)
            assert (await obd.read(12)).value == r
            assert (await obd.read(5)).value == c
            assert (await obd.read(4)).value == pytest.approx(l, abs=0.2)
        scenario.reset()
        client = SsmClient(
            create_ssm_transport(
                driver, await detect_protocol(driver), policy=simulator_policy()
            )
        )
        try:
            identity = await client.initialize()
            assert identity.ssm_id == b"SIM"
            assert identity.rom_id == b"VIRT1"
            assert all(client.supports(55, bit) for bit in (7, 6, 5, 4))
            for index, count in enumerate(roughness):
                if index:
                    scenario.advance(10)
                readings = await client.read_addresses(addresses)
                assert tuple(reading.address for reading in readings) == addresses
                assert tuple(reading.value for reading in readings) == (0, 0, 0, count)
                assert tuple(reading.raw for reading in readings) == (
                    b"\xe8\x00",
                    b"\xe8\x00",
                    b"\xe8\x00",
                    bytes((0xE8, count)),
                )
            scenario.reset()
            assert (await client.read_address(0xD9)).value == 0
        finally:
            await client.close()
    finally:
        await wire.close()
        await server.close()
