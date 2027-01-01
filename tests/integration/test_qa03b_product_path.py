"""QA-03B runs the product path itself: two addresses, four, and two-byte values.

The command line names parameters from the trusted catalog. One-byte entries take
one address, a two-byte entry takes two, high byte first — the exchange itself is
still one byte per address.
"""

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
# The wide entries ask for two more capability bits: 8:0 for engine speed and
# 9:4 for mass airflow, exactly as the catalogue records them.
WIDE_CAPABILITIES = b"\xf1\x10"
WIDE_MEMORY = {
    0x0E: 0x2E,
    0x0F: 0xE0,  # 0x2EE0 = 12000 counts, that is 3000 rpm after x/4
    0x13: 0x01,
    0x14: 0x3E,  # 0x013E = 318, that is 3.18 g/s after x/100
}


def _config(port: int, *parameters: str, repeat: str = "2") -> object:
    arguments = [
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--repeat",
        repeat,
        "--accept-group-read",
    ]
    for parameter in parameters:
        arguments += ["--parameter", parameter]
    return parse_arguments(arguments)


async def _run(
    *parameters: str,
    repeat: str = "2",
    capabilities: bytes = CAPABILITIES,
    memory: dict[int, int] | None = None,
):
    ecu = VirtualEcu(
        ssm_id=b"123",
        rom_id=b"ABCDE",
        capabilities=capabilities,
        memory=MEMORY if memory is None else memory,
    )
    server = SimulatorServer(VirtualElm(ecu))
    await server.start()
    try:
        config = _config(server.port, *parameters, repeat=repeat)
        return await run(
            config,
            lambda: TcpTransport("127.0.0.1", server.port, timeout=5.0),
        )
    finally:
        await server.close()


@pytest.mark.asyncio
async def test_two_addresses_through_the_product_path() -> None:
    report = await _run("p1", "p2")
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
    report = await _run_with_fault("no_data_last", "p1", "p2", "p3", "p4")
    assert report["status"] == "error"
    assert report["notes"] == ["stopped_after_failure"]
    sample = report["samples"][0]
    labels = [label for label, _ in sample["timings"]]
    assert "frame2_no_data" in labels
    assert labels.index("window:ATST FF") < labels.index("frame2_no_data")


@pytest.mark.asyncio
async def test_four_addresses_through_the_product_path() -> None:
    report = await _run("p1", "p2", "p3", "p4", repeat="1")
    assert report["status"] == "ok", report
    assert report["period_ms"] == 450
    assert report["samples"][0]["values"] == ["0x00", "0x30", "0x80", "0x7E"]
    assert report["samples"][0]["frames_sent"] == 3


@pytest.mark.asyncio
async def test_values_are_assembled_from_the_catalog_width() -> None:
    report = await _run("p1", "p2", repeat="1")
    assembled = report["samples"][0]["assembled"]
    assert [item["id"] for item in assembled] == ["p1", "p2"]
    assert [item["value"] for item in assembled] == [0x00, 0x30]
    assert [item["byte_length"] for item in assembled] == [1, 1]
    assert [item["quality"] for item in assembled] == ["good", "good"]


@pytest.mark.asyncio
async def test_one_byte_parameter_alone_is_not_a_group() -> None:
    report = await _run("p1")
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
        config = _config(server.port, "p1", "p2", repeat="3")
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
async def test_a_parameter_outside_the_catalog_stops_the_run() -> None:
    """p14 is a verified candidate but not an approved one: the run refuses it."""
    report = await _run("p1", "p14")
    assert report["status"] == "error"
    assert report["error_code"] == "parameter_outside_catalog"
    assert report["samples"] is None


@pytest.mark.asyncio
async def test_no_report_carries_a_vin_or_a_raw_identity() -> None:
    report = await _run("p1", "p2", repeat="1")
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


@pytest.mark.asyncio
async def test_a_binding_failure_is_not_reported_as_a_catalogue_miss(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The catalogue accepted the entries; a policy that cannot bind says so."""
    from subaru_mcp.hardware_qa03b import runner as runner_module

    def refuse(*_: object) -> object:
        raise ValueError("cannot bind")

    monkeypatch.setattr(runner_module, "build_group_policy", refuse)
    report = await _run("p1", "p2", repeat="1")
    assert report["status"] == "error"
    assert report["error_code"] == "policy_unavailable"
    assert report["samples"] is None


@pytest.mark.asyncio
async def test_two_byte_parameters_are_read_as_pairs() -> None:
    """p8 and p12 occupy four addresses, so the group follows the four-address period."""
    report = await _run(
        "p8",
        "p12",
        repeat="1",
        capabilities=WIDE_CAPABILITIES,
        memory=WIDE_MEMORY,
    )
    assert report["status"] == "ok", report
    assert report["addresses"] == ["0x00000E", "0x00000F", "0x000013", "0x000014"]
    assert report["period_ms"] == 450
    assert [item["byte_length"] for item in report["parameters"]] == [2, 2]
    sample = report["samples"][0]
    assert sample["values"] == ["0x2E", "0xE0", "0x01", "0x3E"]
    assembled = sample["assembled"]
    assert [item["id"] for item in assembled] == ["p8", "p12"]
    # The value is the big-endian pair, high byte first: 0x2EE0 and 0x013E.
    assert [item["value"] for item in assembled] == [0x2EE0, 0x013E]
    assert [item["byte_length"] for item in assembled] == [2, 2]


@pytest.mark.asyncio
async def test_a_wide_parameter_is_granted_only_with_its_own_bit() -> None:
    """Engine speed needs 8:0; the byte-8 bits for the byte parameters are not it."""
    report = await _run(
        "p8",
        "p12",
        repeat="1",
        capabilities=b"\xf0\x10",
        memory=WIDE_MEMORY,
    )
    assert report["status"] == "error"
    assert report["error_code"] == "parameter_not_supported"
    assert report["samples"] is None
    # The report names what was going to be asked for, and no group request went
    # out. The identity probe did happen: without it the capability bits are unknown.
    assert report["addresses"] == ["0x00000E", "0x00000F", "0x000013", "0x000014"]
