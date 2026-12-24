"""TCP acceptance for changing and incomplete capability evidence."""

import pytest

from subaru_mcp.elm.driver import ElmDriver
from subaru_mcp.obd.client import ObdClient
from subaru_mcp.registry.capability import CapabilityStatus
from subaru_mcp.registry.model import ParameterDefinition, Priority, Protocol
from subaru_mcp.registry.obd_resolver import resolve_obd
from subaru_mcp.simulator.ecu import VirtualEcu
from subaru_mcp.simulator.elm import VirtualElm
from subaru_mcp.simulator.server import SimulatorServer
from subaru_mcp.transport.tcp import TcpTransport


def baro() -> ParameterDefinition:
    return ParameterDefinition(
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
        2.0,
        "synthetic",
    )


class ScriptedElm(VirtualElm):
    def __init__(self, ecu: VirtualEcu, code: str, second: bytes) -> None:
        super().__init__(ecu, protocol=code, obd={51: b"\x64"})
        self.second = second

    def exchange(self, command: str) -> bytes:
        if command == "0120":
            return self.second
        return super().exchange(command)


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["3", "6"])
@pytest.mark.parametrize(
    ("response", "status"),
    [
        (b"NO DATA\r>", CapabilityStatus.UNKNOWN),
        (b"412000000000\r>", CapabilityStatus.UNSUPPORTED),
    ],
)
async def test_partial_or_negative_evidence(
    code: str, response: bytes, status: CapabilityStatus
) -> None:
    ecu = VirtualEcu(ssm_id=b"123", rom_id=b"ABCDE", capabilities=b"", memory={})
    server = SimulatorServer(ScriptedElm(ecu, code, response))
    await server.start()
    wire = TcpTransport("127.0.0.1", server.port)
    try:
        await wire.connect()
        driver = ElmDriver(wire)
        for command in ("ATE0", "ATL0", "ATS0"):
            await driver.command(command)
        evidence = await ObdClient(driver).discover_evidence()
        assert evidence.first == bytes.fromhex("00000001")
        assert evidence.second == (
            None if status is CapabilityStatus.UNKNOWN else bytes(4)
        )
        assert resolve_obd(baro(), evidence).status is status
        assert server.commands[3:] == ("0100", "0120")
    finally:
        await wire.close()
        await server.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["3", "6"])
async def test_rediscovery_after_reconfiguration(code: str) -> None:
    ecu = VirtualEcu(ssm_id=b"123", rom_id=b"ABCDE", capabilities=b"", memory={})
    elm = VirtualElm(ecu, protocol=code)
    server = SimulatorServer(elm)
    await server.start()
    wire = TcpTransport("127.0.0.1", server.port)
    try:
        await wire.connect()
        driver = ElmDriver(wire)
        for command in ("ATE0", "ATL0", "ATS0"):
            await driver.command(command)
        client = ObdClient(driver)
        before = await client.discover_evidence()
        elm.set_obd_payloads({51: b"\x64"})
        during = await client.discover_evidence()
        elm.set_obd_payloads({})
        after = await client.discover_evidence()
        assert before == after
        assert resolve_obd(baro(), before).status is CapabilityStatus.UNSUPPORTED
        assert resolve_obd(baro(), during).status is CapabilityStatus.SUPPORTED
        assert server.commands[3:] == ("0100", "0100", "0120", "0100")
    finally:
        await wire.close()
        await server.close()
