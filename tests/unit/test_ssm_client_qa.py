import asyncio
from dataclasses import FrozenInstanceError

import pytest
from ssm_policy_fixtures import scripted_policy

from subaru_mcp.ssm.client import SsmClient, SsmClientError
from subaru_mcp.ssm.codec import SsmCodecError


class Wire:
    read_policy = scripted_policy((*range(85), 100, 101, 0xFFFFFF))

    def __init__(self):
        self.body = b"\xea123ABCDE\x81"
        self.calls = []
        self.closed = 0
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.block = False
        self.fail_at = None
        self.fail_close = False

    async def exchange(self, key, reply):
        self.calls.append(key)
        if self.block:
            self.entered.set()
            await self.release.wait()
        if key == self.fail_at:
            raise TimeoutError("exchange failed")
        return reply

    async def initialize(self):
        return await self.exchange("init", self.body)

    async def read_address(self, address):
        return await self.exchange(address, b"\xe8\xff")

    async def close(self):
        self.closed += 1
        if self.fail_close:
            raise OSError("close failed")


@pytest.mark.asyncio
async def test_immutable_and_boundaries():
    wire = Wire()
    client = SsmClient(wire)
    identity = await client.initialize()
    assert client.supports(8, 0) and client.supports(8, 7)
    assert not client.supports(8, 1)
    with pytest.raises(SsmClientError):
        client.supports(9, 0)
    readings = await client.read_addresses([0, 0xFFFFFF])
    assert tuple(r.value for r in readings) == (255, 255)
    with pytest.raises(FrozenInstanceError):
        identity.rom_id = b"other"
    with pytest.raises(FrozenInstanceError):
        readings[0].value = 0
    await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("body", [b"", b"\xea", b"\xe8123ABCDE"])
async def test_bad_identity(body):
    wire = Wire()
    wire.body = body
    client = SsmClient(wire)
    with pytest.raises(SsmCodecError):
        await client.initialize()
    assert wire.closed == 1
    with pytest.raises(SsmClientError):
        await client.initialize()


@pytest.mark.asyncio
@pytest.mark.parametrize("initializing", [True, False])
async def test_active_cancel(initializing):
    wire = Wire()
    client = SsmClient(wire)
    if not initializing:
        await client.initialize()
    wire.block = True
    task = asyncio.create_task(
        client.initialize() if initializing else client.read_address(1)
    )
    await asyncio.wait_for(wire.entered.wait(), 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert wire.closed == 1
    with pytest.raises(SsmClientError):
        await client.initialize()


@pytest.mark.asyncio
async def test_waiting_cancel_and_snapshot():
    wire = Wire()
    client = SsmClient(wire)
    await client.initialize()
    wire.block = True
    addresses = [1, 2]
    active = asyncio.create_task(client.read_addresses(addresses))
    await asyncio.wait_for(wire.entered.wait(), 1)
    addresses[:] = [99]
    waiting = asyncio.create_task(client.read_address(3))
    await asyncio.sleep(0)
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    wire.release.set()
    assert tuple(r.address for r in await active) == (1, 2)
    assert wire.calls == ["init", 1, 2]
    assert wire.closed == 0
    await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("fail_close", [True, False])
async def test_batch_failure(fail_close):
    wire = Wire()
    client = SsmClient(wire)
    await client.initialize()
    wire.fail_at = 2
    wire.fail_close = fail_close
    with pytest.raises(TimeoutError, match="exchange failed") as error:
        await client.read_addresses([1, 2, 3])
    assert wire.calls == ["init", 1, 2]
    assert wire.closed == 1
    if fail_close:
        assert any("close failed" in note for note in error.value.__notes__)
    await client.close()
    assert wire.closed == 1
    with pytest.raises(SsmClientError):
        client.supports(8, 0)


@pytest.mark.asyncio
async def test_explicit_close_failure():
    wire = Wire()
    client = SsmClient(wire)
    await client.initialize()
    wire.fail_close = True
    with pytest.raises(OSError, match="close failed"):
        await client.close()
    await client.close()
    assert wire.closed == 1
    with pytest.raises(SsmClientError):
        await client.read_address(1)


@pytest.mark.asyncio
async def test_large_batch_and_serialization():
    wire = Wire()
    client = SsmClient(wire)
    await client.initialize()
    addresses = list(range(85))
    first, second = await asyncio.gather(
        client.read_addresses(addresses), client.read_addresses([100, 101])
    )
    assert tuple(r.address for r in first) == tuple(addresses)
    assert tuple(r.address for r in second) == (100, 101)
    assert wire.calls == ["init", *addresses, 100, 101]
    await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("addresses", [[], b"123", "123", [1, False]])
async def test_invalid_batch(addresses):
    wire = Wire()
    client = SsmClient(wire)
    await client.initialize()
    with pytest.raises(SsmCodecError):
        await client.read_addresses(addresses)
    assert wire.calls == ["init"]
    assert wire.closed == 0
    await client.close()
