"""SSM2-01: audit both the TCP write boundary and the simulator history."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from test_diagnostic_acceptance_qa import running
from test_scheduler_acceptance import definitions

from subaru_mcp.collector.executor import DiagnosticReadingExecutor
from subaru_mcp.collector.loop import TelemetryCollectionLoop
from subaru_mcp.collector.model import SessionConfig
from subaru_mcp.elm.driver import ElmCommandRejected, ElmDriver, ElmProtocolError
from subaru_mcp.registry.capability import CapabilityStatus, ResolvedParameter
from subaru_mcp.registry.model import Capability, ParameterRegistry, Priority, Protocol
from subaru_mcp.registry.resolved_catalog import ResolvedParameterCatalog
from subaru_mcp.scheduler.configuration import PollingOverride
from subaru_mcp.scheduler.model import PollingTask, period_ns
from subaru_mcp.ssm.client import SsmClient
from subaru_mcp.ssm.factory import create_ssm_transport
from subaru_mcp.ssm.policy import SsmReadPolicy
from subaru_mcp.telemetry.clock import ManualClock

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.parametrize("code", ["6", "3"], ids=["can", "kline"]),
]
C4 = definitions().get("c4")
DENIED = (PermissionError, ElmCommandRejected, ElmProtocolError)


@asynccontextmanager
async def connected(code, *, entries=(C4,), rom=b"VIRT1", scenario="healthy"):
    async with running(scenario, code) as (server, wire):
        driver = ElmDriver(wire)
        options = {}
        if entries is not None:
            options["policy"] = SsmReadPolicy(ParameterRegistry(entries), b"SIM", rom)
        transport = create_ssm_transport(driver, {"code": code}, **options)
        client = SsmClient(transport)
        try:
            await client.initialize()
            before = server.commands
            writes = []
            write = wire.write

            async def observe(data):
                writes.append(data)
                await write(data)

            wire.write = observe

            def check(count=0):
                command = ("05" if code == "3" else "") + "A8000000D9"
                assert writes == [(command + "\r").encode()] * count
                assert server.commands == before + (command,) * count

            yield client, transport, driver, check
        finally:
            await client.close()


def task(definition):
    parameter = ResolvedParameter(definition, CapabilityStatus.SUPPORTED, "synthetic")
    return PollingTask(parameter, period_ns(definition.target_hz), 0)


def executor(client):
    return DiagnosticReadingExecutor(
        SessionConfig("same-id", Protocol.SSM),
        ManualClock(utc_start=datetime(2026, 1, 1, tzinfo=UTC)),
        ssm_client=client,
    )


@pytest.mark.parametrize("entry", ["execute", "execute_record"])
async def test_a01_allowed_single_read(code, entry):
    async with connected(code) as (client, _, _, check):
        selected = task(replace(C4, priority=Priority.LOW, target_hz=2))
        result = await getattr(executor(client), entry)(selected, sequence=0)
        sample = result if entry == "execute" else result.record
        assert sample.parameter_id == "c4" and sample.value == 0
        check(1)


@pytest.mark.parametrize(
    "variant",
    ["absent", "unsupported", "short", "rom", "ambiguous", "multibyte", "obd"],
)
async def test_a02_no_permission(code, variant):
    options = {
        "absent": {"entries": None},
        "unsupported": {"scenario": "unsupported_parameter"},
        "short": {"entries": (replace(C4, capability=Capability(253, 4)),)},
        "rom": {"rom": b"VIRT2"},
        "ambiguous": {"entries": (C4, replace(C4, id="alias"))},
        "multibyte": {"entries": (replace(C4, byte_length=2),)},
        "obd": {"entries": (definitions().get("rpm"),)},
    }
    async with connected(code, **options[variant]) as (client, transport, _, check):
        with pytest.raises(PermissionError):
            await client.read_address(C4.address)
        check()
        with pytest.raises(DENIED):
            await transport.read_address(C4.address)
        check()


@pytest.mark.parametrize(
    "change",
    [{"id": "unknown"}, {"address": 0xD8}, {"unit": "other"}, {"source": "foreign"}],
)
async def test_a02_forged_supported_task(code, change):
    async with connected(code, entries=(C4, definitions().get("c3"))) as (
        client,
        _,
        _,
        check,
    ):
        service = executor(client)
        forged = task(replace(C4, **change))
        with pytest.raises(PermissionError):
            TelemetryCollectionLoop(service.config, service.clock, service, (forged,))
        with pytest.raises(PermissionError):
            await service.execute_record(forged, sequence=0)
        check()


async def test_a02_runtime_catalog_cannot_grant_an_address(code):
    async with connected(code) as (client, _, _, check):
        service = executor(client)
        initial = task(C4)
        extra = task(definitions().get("c3"))
        catalog = ResolvedParameterCatalog((initial.parameter, extra.parameter))
        loop = TelemetryCollectionLoop(
            service.config, service.clock, service, (initial,), catalog=catalog
        )

        async def change(record):
            assert record.parameter_id == "c4"
            previous = loop.configuration_snapshot()
            with pytest.raises(PermissionError):
                loop.request_reconfiguration((PollingOverride("c3", enabled=True),))
            assert loop.configuration_snapshot() == previous
            loop.request_stop()

        await asyncio.wait_for(loop.run_records(change), 2)
        check(1)


async def test_a03_encoded_address_must_match_requested_address(code, monkeypatch):
    async with connected(code, entries=(C4, definitions().get("c3"))) as (
        client,
        _,
        _,
        check,
    ):
        # Both addresses are valid individually. The final frame must still
        # correspond to the particular request validated by the service.
        monkeypatch.setattr(
            "subaru_mcp.elm.driver.encode_read", lambda _: bytes.fromhex("A8000000D8")
        )
        with pytest.raises(ElmCommandRejected):
            await client.read_address(C4.address)
        check()


@pytest.mark.parametrize(
    "variant", ["unbound", "foreign", "address", "mode", "transport"]
)
async def test_a03_last_mile(code, variant):
    entries = None if variant == "unbound" else (C4,)
    async with connected(code, entries=entries) as (_, transport, driver, check):
        owner = transport.session._owner
        can = (code == "6") != (variant == "mode")
        read = driver.ssm_can_read if can else driver.ssm_kline_read
        with pytest.raises(DENIED):
            if variant == "transport":
                await transport.read_address(0xD8)
            else:
                await read(
                    0xD8 if variant == "address" else 0xD9,
                    _owner=object() if variant == "foreign" else owner,
                )
        check()


async def test_a03_init_cannot_send_read_without_grant(code, monkeypatch):
    async with connected(code, entries=None) as (_, transport, driver, check):
        initialize = (
            driver.ssm_can_initialize if code == "6" else driver.ssm_kline_initialize
        )
        monkeypatch.setattr(
            "subaru_mcp.elm.driver.encode_init", lambda _: bytes.fromhex("A8000000D9")
        )
        with pytest.raises(ElmCommandRejected):
            await initialize(_owner=transport.session._owner)
        check()


async def test_a03_direct_unowned_driver(code):
    async with running("healthy", code) as (server, wire):
        driver = ElmDriver(wire)
        read = driver.ssm_can_read if code == "6" else driver.ssm_kline_read
        with pytest.raises(ElmCommandRejected):
            await read(0xD9)
        assert server.commands == ()


async def test_a04_reconnected_stream(code):
    async with connected(code) as (client, _, driver, check):
        await driver.transport.close()
        await driver.transport.connect()
        with pytest.raises(DENIED):
            await client.read_address(0xD9)
        check()


async def test_a04_denied_exchange_has_no_poll_result(code):
    async with connected(code) as (client, _, driver, check):
        service = executor(client)
        await driver.transport.close()
        await driver.transport.connect()
        with pytest.raises(ElmCommandRejected):
            await service.execute_record(task(C4), sequence=0)
        check()


async def test_a04_previous_owner_same_session_id(code):
    async with connected(code) as (first, transport, _, check):
        previous = transport.session._owner
        previous_id = executor(first).config.session_id
        check()
    async with connected(code) as (second, _, driver, check):
        assert executor(second).config.session_id == previous_id
        read = driver.ssm_can_read if code == "6" else driver.ssm_kline_read
        with pytest.raises(ElmProtocolError):
            await read(C4.address, _owner=previous)
        check()
        await second.read_address(C4.address)
        check(1)


async def test_a04_retired_driver_has_no_poll_result(code):
    async with connected(code) as (client, transport, _, check):
        service = executor(client)
        await transport.session.close()
        with pytest.raises(DENIED):
            await service.execute_record(task(C4), sequence=0)
        check()


async def test_a04_revoked_while_waiting(code):
    async with connected(code) as (_, transport, driver, check):
        read = driver.ssm_can_read if code == "6" else driver.ssm_kline_read
        entered = asyncio.Event()

        async def queued():
            entered.set()
            await read(0xD9, _owner=transport.session._owner)

        async with driver._lock:
            pending = asyncio.create_task(queued())
            await asyncio.wait_for(entered.wait(), 2)
            await transport.session.close()
        with pytest.raises(DENIED):
            await asyncio.wait_for(pending, 2)
        check()


async def test_a05_batch_preflight(code):
    async with connected(code) as (client, _, _, check):
        with pytest.raises(PermissionError):
            await client.read_addresses((0xD9, 0xD8))
        check()
        await client.read_address(0xD9)
        check(1)


async def test_a05_batch_revoked_after_first(code, monkeypatch):
    async with connected(code) as (client, transport, _, check):
        read = transport.read_address

        async def revoke(address):
            body = await read(address)
            await transport.session.close()
            return body

        monkeypatch.setattr(transport, "read_address", revoke)
        with pytest.raises(DENIED):
            await client.read_addresses((0xD9, 0xD9))
        check(1)
