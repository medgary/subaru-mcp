import asyncio

import pytest
from test_obd_tcp import session

from subaru_mcp.obd.client import ObdClient
from subaru_mcp.obd.evidence import ObdCapabilityEvidence


@pytest.mark.asyncio
async def test_extended_fragmented_tcp() -> None:
    async with session([b"410000000001\r>", b"412000002000\r>"]) as (
        driver,
        commands,
        _,
    ):
        assert await ObdClient(driver).discover_evidence() == ObdCapabilityEvidence(
            bytes.fromhex("00000001"), bytes.fromhex("00002000")
        )
        assert commands == [b"0100\r", b"0120\r"]


@pytest.mark.asyncio
async def test_parallel_scalar_and_discovery_framing() -> None:
    # The caller owns the session; this checks command-level serialization only.
    async with session([b"410000000000\r>", b"410C1F40\r>"]) as (driver, commands, _):
        client = ObdClient(driver)
        evidence, reading = await asyncio.gather(
            client.discover_evidence(), client.read(12)
        )
        assert evidence == ObdCapabilityEvidence(bytes(4))
        assert reading.value == 2000
        assert commands == [b"0100\r", b"010C\r"]
