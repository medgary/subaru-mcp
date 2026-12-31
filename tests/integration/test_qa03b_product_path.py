"""QA-03B runs the product path itself, twice: on two addresses and on four."""

import pytest

from subaru_mcp.hardware_qa03b.config import parse_arguments
from subaru_mcp.hardware_qa03b.runner import run, status_ok
from subaru_mcp.simulator.ecu import VirtualEcu
from subaru_mcp.simulator.elm import VirtualElm
from subaru_mcp.simulator.server import SimulatorServer
from subaru_mcp.transport.tcp import TcpTransport

# Byte 8 of the capability block has to carry bits 7..4, as the catalog asks.
CAPABILITIES = b"\xf0"
MEMORY = {0x07: 0x00, 0x08: 0x30, 0x09: 0x80, 0x0A: 0x7E}


def _config(port: int, *addresses: str, repeat: str = "2") -> object:
    arguments = [
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--repeat",
        repeat,
        "--accept-group-read",
    ]
    for address in addresses:
        arguments += ["--address", address]
    return parse_arguments(arguments)


async def _run(*addresses: str, repeat: str = "2"):
    ecu = VirtualEcu(
        ssm_id=b"123", rom_id=b"ABCDE", capabilities=CAPABILITIES, memory=MEMORY
    )
    server = SimulatorServer(VirtualElm(ecu))
    await server.start()
    try:
        config = _config(server.port, *addresses, repeat=repeat)
        return await run(
            config,
            lambda: TcpTransport("127.0.0.1", server.port, timeout=5.0),
        )
    finally:
        await server.close()


@pytest.mark.asyncio
async def test_two_addresses_through_the_product_path() -> None:
    report = await _run("0x000007", "0x000008")
    assert report["status"] == "ok", report
    assert status_ok(report) is True
    assert report["summary"]["ok"] == 2
    assert report["period_ms"] == 300
    first = report["samples"][0]
    assert first["values"] == ["0x00", "0x30"]
    assert first["status"] == "ok"
    assert report["identity"]["complete"] is True
    assert report["identity"]["declared_length"] == report["identity"]["received_bytes"]
    # The second read has to keep the period after the first exchange ended, and
    # every read carries its own frame marks.
    second = report["samples"][1]
    assert second["gap_ms"] is not None
    assert report["period_ms"] - 1 <= second["gap_ms"]
    assert second["started_ms"] > first["started_ms"]
    assert first["timings"]


async def _run_with_fault(fault: str, *addresses: str):
    ecu = VirtualEcu(
        ssm_id=b"123", rom_id=b"ABCDE", capabilities=CAPABILITIES, memory=MEMORY
    )
    server = SimulatorServer(VirtualElm(ecu, group_fault=fault))
    await server.start()
    try:
        config = _config(server.port, *addresses, repeat="1")
        return await run(
            config,
            lambda: TcpTransport("127.0.0.1", server.port, timeout=5.0),
        )
    finally:
        await server.close()


@pytest.mark.asyncio
async def test_a_lost_answer_names_the_window_that_expired() -> None:
    report = await _run_with_fault(
        "no_data_last", "0x000007", "0x000008", "0x000009", "0x00000A"
    )
    assert report["status"] == "error"
    assert report["notes"] == ["stopped_after_failure"]
    sample = report["samples"][0]
    labels = [label for label, _ in sample["timings"]]
    assert "frame2_no_data" in labels
    assert labels.index("window:ATST FF") < labels.index("frame2_no_data")


@pytest.mark.asyncio
async def test_four_addresses_through_the_product_path() -> None:
    report = await _run("0x000007", "0x000008", "0x000009", "0x00000A", repeat="1")
    assert report["status"] == "ok", report
    assert report["period_ms"] == 450
    assert report["samples"][0]["values"] == ["0x00", "0x30", "0x80", "0x7E"]
    assert report["samples"][0]["frames_sent"] == 3


@pytest.mark.asyncio
async def test_values_are_assembled_from_the_catalog_width() -> None:
    report = await _run("0x000007", "0x000008", repeat="1")
    assembled = report["samples"][0]["assembled"]
    assert [item["id"] for item in assembled] == ["p1", "p2"]
    assert [item["value"] for item in assembled] == [0x00, 0x30]
    assert [item["byte_length"] for item in assembled] == [1, 1]
    assert [item["quality"] for item in assembled] == ["good", "good"]


@pytest.mark.asyncio
async def test_one_byte_address_alone_is_not_a_group() -> None:
    report = await _run("0x000007")
    assert report["status"] == "error"
    assert report["error_code"] == "group_size_invalid"
    assert report["samples"] is None


@pytest.mark.asyncio
async def test_a_failed_restore_stops_the_run() -> None:
    """The adapter keeps ATCAF0; the run says so instead of carrying on."""
    ecu = VirtualEcu(
        ssm_id=b"123", rom_id=b"ABCDE", capabilities=b"\xf0", memory=MEMORY
    )
    adapter = VirtualElm(ecu)
    original = adapter.exchange

    def refuse_restore(command: str) -> bytes:
        if command == "ATST 32":
            return b"ATST 32\r?\r>"
        return original(command)

    adapter.exchange = refuse_restore  # type: ignore[method-assign]
    server = SimulatorServer(adapter)
    await server.start()
    try:
        config = _config(server.port, "0x000007", "0x000008", repeat="3")
        report = await run(
            config, lambda: TcpTransport("127.0.0.1", server.port, timeout=5.0)
        )
    finally:
        await server.close()
    assert report["samples"][0]["restored"] is False
    assert report["samples"][0]["values"] == ["0x00", "0x30"]
    assert "stopped_after_failed_restore" in report["notes"]
    assert len(report["samples"]) == 1


@pytest.mark.asyncio
async def test_an_address_outside_the_catalog_stops_the_run() -> None:
    report = await _run("0x000007", "0x00000B")
    assert report["status"] == "error"
    assert report["error_code"] == "address_outside_catalog"
    assert report["samples"] is None


@pytest.mark.asyncio
async def test_no_report_carries_a_vin_or_a_raw_identity() -> None:
    report = await _run("0x000007", "0x000008", repeat="1")
    text = repr(report)
    assert "123" not in str(report["identity"])
    assert set(report["identity"]) == {
        "declared_length",
        "received_bytes",
        "lines",
        "buffer_full",
        "padded",
        "complete",
        "sha256_16",
    }
    assert "VIN" not in text.upper()
