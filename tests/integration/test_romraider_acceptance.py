"""Synthetic XML through the real read-only TCP diagnostic stack."""

import hashlib

import pytest
from ssm_policy_fixtures_tcp import simulator_policy

from subaru_mcp.elm.driver import ElmDriver
from subaru_mcp.registry.mapping import convert_u8, map_romraider
from subaru_mcp.registry.romraider import parse_romraider
from subaru_mcp.simulator.diagnostic import DiagnosticScenario
from subaru_mcp.simulator.ecu import VirtualEcu
from subaru_mcp.simulator.elm import VirtualElm
from subaru_mcp.simulator.server import SimulatorServer
from subaru_mcp.ssm.client import SsmClient
from subaru_mcp.ssm.factory import create_ssm_transport
from subaru_mcp.transport.tcp import TcpTransport

# Independently specified synthetic metadata and byte/value pairs.
ROWS = (
    ("P70", 0xD9, 55, 4, "misfire count", "x", 17, 17.0),
    ("P63", 0xCE, 55, 7, "misfire count", "x", 0, 0.0),
    ("P64", 0xCF, 55, 6, "misfire count", "x", 0, 0.0),
    ("P69", 0xD8, 55, 5, "misfire count", "x", 0, 0.0),
    ("P1", 7, 8, 7, "%", "x*100/255", 255, 100.0),
    ("P2", 8, 8, 6, "C", "x-40", 130, 90.0),
    ("P3", 9, 8, 5, "%", "(x-128)*100/128", 144, 12.5),
    ("P4", 10, 8, 4, "%", "(x-128)*100/128", 112, -12.5),
)


def registry():
    body = "".join(
        f'<parameter id="{pid}" name="Synthetic {pid}" ecubyteindex="{index}" '
        f'ecubit="{bit}" target="1"><address>0x{address:06X}</address>'
        f'<conversions><conversion units="{unit}" expr="{expr}"/>'
        "</conversions></parameter>"
        for pid, address, index, bit, unit, expr, _, _ in ROWS
    )
    xml = (
        '<logger><protocols><protocol id="SSM"><parameters>'
        + body
        + "</parameters></protocol></protocols></logger>"
    ).encode()
    result = map_romraider(
        parse_romraider(xml, source="synthetic.xml"),
        selections=[(row[0], row[4]) for row in ROWS],
    )
    digest = hashlib.sha256(xml).hexdigest()
    for definition, row in zip(result.definitions(), ROWS, strict=True):
        assert definition.id == row[0].lower()
        assert definition.source == f"synthetic.xml sha256={digest} id={row[0]}"
    return result


def read_command(protocol, address):
    return ("05" if protocol == "3" else "") + f"A800{address:06X}"


def expected_commands(protocol, addresses):
    if protocol == "3":
        config = ("ATSP3", "ATIB48", "ATH1", "ATBI", "ATSH8010F0", "01BF")
    else:
        config = ("ATSP6", "ATCAF1", "ATH0", "ATSH7E0", "ATCRA7E8", "AA")
    return config + tuple(read_command(protocol, address) for address in addresses)


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", ["3", "6"])
async def test_all_imported_parameters(protocol):
    capabilities = bytearray(48)
    capabilities[0] = capabilities[47] = 0xF0
    ecu = VirtualEcu(
        ssm_id=b"SIM",
        rom_id=b"VIRT1",
        capabilities=bytes(capabilities),
        memory={row[1]: row[6] for row in ROWS},
    )
    server = SimulatorServer(VirtualElm(ecu, protocol=protocol))
    await server.start()
    wire = TcpTransport("127.0.0.1", server.port)
    client = SsmClient(
        create_ssm_transport(
            ElmDriver(wire), {"code": protocol}, policy=simulator_policy(registry())
        )
    )
    try:
        await wire.connect()
        await client.initialize()
        for definition, row in zip(registry().definitions(), ROWS, strict=True):
            capability = definition.capability
            assert capability is not None
            assert (capability.byte_index, capability.bit) == (row[2], row[3])
            assert client.supports(capability.byte_index, capability.bit)
            reading = await client.read_address(definition.address)
            assert reading.raw == bytes((0xE8, row[6]))
            assert convert_u8(definition.conversion, reading.value) == pytest.approx(
                row[7]
            )
        assert server.commands == expected_commands(protocol, [row[1] for row in ROWS])
    finally:
        await client.close()
        await wire.close()
        await server.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", ["3", "6"])
@pytest.mark.parametrize("name", ["healthy", "p0304_hot_load", "unsupported_parameter"])
async def test_imported_roughness_scenarios(protocol, name):
    scenario = DiagnosticScenario(name, protocol=protocol)
    server = SimulatorServer(scenario.adapter)
    await server.start()
    wire = TcpTransport("127.0.0.1", server.port)
    client = SsmClient(
        create_ssm_transport(
            ElmDriver(wire), {"code": protocol}, policy=simulator_policy(registry())
        )
    )
    addresses = []
    try:
        await wire.connect()
        await client.initialize()
        definitions = registry().definitions()[:4]
        for step, count in enumerate((0, 0, 0, 0, 0, 2, 8, 17, 21, 21, 21)):
            if step:
                scenario.advance(10)
            for definition in definitions:
                capability = definition.capability
                assert capability is not None
                supported = client.supports(capability.byte_index, capability.bit)
                assert supported == (
                    name != "unsupported_parameter" or definition.id != "p70"
                )
                if not supported:
                    continue
                reading = await client.read_address(definition.address)
                addresses.append(definition.address)
                expected = (
                    count if name == "p0304_hot_load" and definition.id == "p70" else 0
                )
                assert convert_u8(definition.conversion, reading.value) == expected
        assert server.commands == expected_commands(protocol, addresses)
    finally:
        await client.close()
        await wire.close()
        await server.close()
