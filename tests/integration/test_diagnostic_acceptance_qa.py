"""Acceptance of session boundaries and recovery before telemetry collection."""

from contextlib import asynccontextmanager

import pytest
from ssm_policy_fixtures_tcp import simulator_policy

from subaru_mcp.elm.driver import ElmCommandRejected, ElmDriver, ElmProtocolError
from subaru_mcp.elm.protocol import detect_protocol
from subaru_mcp.exceptions import TransportDisconnected
from subaru_mcp.obd.client import ObdClient
from subaru_mcp.simulator.diagnostic import DiagnosticScenario
from subaru_mcp.simulator.faults import (
    Fault,
    FaultInjectionEngine,
    FaultKind,
    ScheduledFault,
)
from subaru_mcp.simulator.server import SimulatorServer
from subaru_mcp.ssm.client import SsmClient, SsmClientError
from subaru_mcp.ssm.factory import create_ssm_transport
from subaru_mcp.transport.tcp import TcpTransport


@asynccontextmanager
async def running(name, protocol, faults=None):
    scenario = DiagnosticScenario(name, protocol=protocol)
    server = SimulatorServer(scenario.adapter, faults=faults)
    await server.start()
    wire = TcpTransport("127.0.0.1", server.port)
    try:
        await wire.connect()
        yield server, wire
    finally:
        await wire.close()
        await server.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", ["3", "6"])
async def test_capability_gated_collection(protocol):
    async with running("unsupported_parameter", protocol) as (server, wire):
        driver = ElmDriver(wire)
        client = SsmClient(
            create_ssm_transport(
                driver, await detect_protocol(driver), policy=simulator_policy()
            )
        )
        try:
            await client.initialize()
            before = server.commands
            addresses = (0xCE, 0xCF, 0xD8, 0xD9)
            supported = tuple(
                address
                for address, bit in zip(addresses, (7, 6, 5, 4), strict=True)
                if client.supports(55, bit)
            )
            assert supported == addresses[:3]
            readings = await client.read_addresses(supported)
            assert tuple(r.address for r in readings) == supported
            assert len(server.commands) == len(before) + 3
            assert all(
                not cmd.endswith("0000D9") for cmd in server.commands[len(before) :]
            )
        finally:
            await client.close()
        assert not wire.connected


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", ["3", "6"])
async def test_ownership_and_read_only_boundary(protocol):
    async with running("healthy", protocol) as (server, wire):
        driver = ElmDriver(wire)
        with pytest.raises(ElmCommandRejected):
            await driver.obd_command("04")
        assert server.commands == ()
        client = SsmClient(
            create_ssm_transport(
                driver, await detect_protocol(driver), policy=simulator_policy()
            )
        )
        try:
            await client.initialize()
            before = server.commands
            with pytest.raises(ElmProtocolError):
                await ObdClient(driver).read(12)
            with pytest.raises(ElmCommandRejected):
                await driver.command("B00000D901")
            assert server.commands == before
            assert (await client.read_address(0xD9)).value == 0
        finally:
            await client.close()
        await client.close()
        with pytest.raises(SsmClientError):
            await client.read_address(0xD9)
        assert not wire.connected


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", ["3", "6"])
async def test_disconnect_requires_new_session(protocol):
    # Four detection commands, five configuration commands, one init, then read.
    faults = FaultInjectionEngine((ScheduledFault(11, Fault(FaultKind.DISCONNECT)),))
    async with running("healthy", protocol, faults) as (server, wire):
        driver = ElmDriver(wire)
        client = SsmClient(
            create_ssm_transport(
                driver, await detect_protocol(driver), policy=simulator_policy()
            )
        )
        try:
            await client.initialize()
            with pytest.raises(TransportDisconnected):
                await client.read_address(0xD9)
            assert not wire.connected
            assert len(server.commands) == 11
            with pytest.raises(SsmClientError):
                await client.read_address(0xD9)
            assert len(server.commands) == 11
        finally:
            await client.close()
        await wire.connect()
        fresh = ElmDriver(wire)
        replacement = SsmClient(
            create_ssm_transport(
                fresh, await detect_protocol(fresh), policy=simulator_policy()
            )
        )
        try:
            await replacement.initialize()
            assert (await replacement.read_address(0xD9)).value == 0
        finally:
            await replacement.close()
        assert not wire.connected
