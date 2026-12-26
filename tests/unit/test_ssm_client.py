import asyncio

import pytest
from ssm_policy_fixtures import scripted_policy

from subaru_mcp.registry.model import Capability
from subaru_mcp.ssm.client import SsmClient, SsmClientError, SsmReading
from subaru_mcp.ssm.codec import SsmCodecError


class FakeTransport:
    read_policy = scripted_policy((0, 1, 2, 3, 0xD9, 0xFFFFFF), Capability(55, 4))

    def __init__(self, opcode=0xEA):
        self.body = bytes([opcode]) + b"123ABCDE" + bytes(47) + b"\x90"
        self.calls = []
        self.reply = b"\xe8\x03"
        self.closed = 0

    async def initialize(self):
        self.calls.append("init")
        await asyncio.sleep(0)
        return self.body

    async def read_address(self, address):
        self.calls.append(address)
        await asyncio.sleep(0)
        return self.reply

    async def close(self):
        self.closed += 1


@pytest.mark.asyncio
@pytest.mark.parametrize("opcode", [0xEA, 0xFF])
async def test_identity(opcode):
    wire = FakeTransport(opcode)
    client = SsmClient(wire)
    identity = await client.initialize()
    assert identity.ssm_id == b"123"
    assert identity.rom_id == b"ABCDE"
    assert identity.capabilities == bytes(47) + b"\x90"
    assert await client.initialize() is identity
    assert wire.calls == ["init"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("bit", "expected"), [(7, True), (6, False), (5, False), (4, True)]
)
async def test_support(bit, expected):
    client = SsmClient(FakeTransport())
    await client.initialize()
    assert client.supports(55, bit) is expected


@pytest.mark.asyncio
async def test_unknown_capability():
    client = SsmClient(FakeTransport())
    await client.initialize()
    with pytest.raises(SsmClientError):
        client.supports(56, 4)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("index", "bit"), [(7, 0), (55, -1), (55, 8), (True, 0), (55, True)]
)
async def test_invalid_capability(index, bit):
    client = SsmClient(FakeTransport())
    await client.initialize()
    with pytest.raises(ValueError):
        client.supports(index, bit)


@pytest.mark.asyncio
async def test_read():
    wire = FakeTransport()
    client = SsmClient(wire)
    await client.initialize()
    assert await client.read_address(0xD9) == SsmReading(0xD9, 3, b"\xe8\x03")
    assert wire.calls == ["init", 0xD9]


@pytest.mark.asyncio
async def test_batch():
    wire = FakeTransport()
    client = SsmClient(wire)
    await client.initialize()
    readings = await client.read_addresses([0xD9, 0, 0xD9, 0xFFFFFF])
    assert tuple(r.address for r in readings) == (0xD9, 0, 0xD9, 0xFFFFFF)
    assert wire.calls == ["init", 0xD9, 0, 0xD9, 0xFFFFFF]


@pytest.mark.asyncio
@pytest.mark.parametrize("address", [-1, 0x1000000, True])
async def test_invalid_address(address):
    wire = FakeTransport()
    client = SsmClient(wire)
    await client.initialize()
    with pytest.raises(SsmCodecError):
        await client.read_address(address)
    assert wire.calls == ["init"]
    assert wire.closed == 0


@pytest.mark.asyncio
async def test_batch_prevalidation():
    wire = FakeTransport()
    client = SsmClient(wire)
    await client.initialize()
    with pytest.raises(SsmCodecError):
        await client.read_addresses([0xD9, -1])
    assert wire.calls == ["init"]


@pytest.mark.asyncio
async def test_before_init():
    wire = FakeTransport()
    client = SsmClient(wire)
    with pytest.raises(SsmClientError):
        await client.read_address(0xD9)
    assert wire.calls == []


@pytest.mark.asyncio
async def test_close():
    wire = FakeTransport()
    client = SsmClient(wire)
    await client.close()
    await client.close()
    assert wire.closed == 1
    with pytest.raises(SsmClientError):
        await client.initialize()


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", [b"\xe8", b"\xe8\x01\x02", b"\xea\x03"])
async def test_bad_reply(reply):
    wire = FakeTransport()
    client = SsmClient(wire)
    await client.initialize()
    wire.reply = reply
    with pytest.raises(SsmCodecError):
        await client.read_address(0xD9)
    assert wire.closed == 1


@pytest.mark.asyncio
async def test_serialization():
    wire = FakeTransport()
    client = SsmClient(wire)
    await asyncio.gather(client.initialize(), client.initialize())
    await asyncio.gather(client.read_addresses([1, 2]), client.read_address(3))
    assert wire.calls == ["init", 1, 2, 3]
