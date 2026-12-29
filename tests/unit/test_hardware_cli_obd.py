"""CLI-03 through CLI-07: OBD discovery, support, and snapshot semantics."""

from datetime import UTC, datetime
from typing import Any

import pytest
from test_hardware_cli_support import (
    DEFAULT_ADAPTER,
    ScriptedTransport,
    adapter_responses,
    make_config,
    prompt_line,
)

from subaru_mcp.exceptions import TransportError
from subaru_mcp.hardware.config import Operation
from subaru_mcp.hardware.runner import run_operation

pytestmark = pytest.mark.asyncio

KNOWN_PIDS = ["04", "05", "06", "07", "0B", "0C", "0D", "0E", "0F", "10", "11", "33"]
TOP_LEVEL_KEYS = [
    "schema_version",
    "run_id",
    "operation",
    "started_utc",
    "ended_utc",
    "elapsed_ms",
    "status",
    "last_phase",
    "protocol",
    "steps",
    "obd",
    "ssm",
    "error_code",
    "cleanup_error",
]


def obd_responses(
    first: str | None,
    second: str | None = "00002000",
    *,
    adapter: str = DEFAULT_ADAPTER,
    protocol: str = "6",
    name: str | None = None,
    scalars: dict[str, str] | None = None,
) -> dict[str, bytes | BaseException | None]:
    responses: dict[str, bytes | BaseException | None] = adapter_responses(
        adapter, protocol=protocol, name=name
    )
    if first is None:
        responses["0100"] = prompt_line("NO DATA")
    else:
        responses["0100"] = prompt_line(f"4100 {first}")
        if int(first, 16) & 1:
            responses["0120"] = (
                prompt_line("NO DATA")
                if second is None
                else prompt_line(f"4120 {second}")
            )
    for pid, payload in (scalars or {}).items():
        responses[f"01{pid}"] = prompt_line(f"41{pid}{payload}")
    responses["0140"] = prompt_line("?")
    return responses


def candidates(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {item["pid"]: item for item in report["obd"]["candidates"]}


def command_for(transport: ScriptedTransport, pid: int) -> str:
    return f"01{pid:02X}"


async def run_snapshot(
    transport: ScriptedTransport,
    *,
    timeout: float = 1.0,
    overall_timeout: float = 5.0,
) -> dict[str, Any]:
    config = make_config(operation=Operation.SNAPSHOT, timeout=timeout)
    return await run_operation(config, transport, overall_timeout=overall_timeout)


async def run_inventory(
    transport: ScriptedTransport,
    *,
    timeout: float = 1.0,
    overall_timeout: float = 5.0,
) -> dict[str, Any]:
    config = make_config(operation=Operation.INVENTORY, timeout=timeout)
    return await run_operation(config, transport, overall_timeout=overall_timeout)


async def test_report_has_exact_common_schema_and_no_raw_adapter_text() -> None:
    adapter = "PRIVATE-ADAPTER-MARKER"
    transport = ScriptedTransport(obd_responses("08100000", adapter=adapter))
    report = await run_operation(
        make_config(operation=Operation.INVENTORY, adapter=adapter),
        transport,
    )
    assert list(report) == TOP_LEVEL_KEYS
    assert report["schema_version"] == "hardware-qa/1"
    assert report["operation"] == "inventory"
    assert report["status"] == "ok"
    assert report["error_code"] is None
    assert report["cleanup_error"] is None
    assert report["ssm"] is None
    assert report["protocol"] == {
        "probe": {"code": "6", "automatic": True, "family": "CAN"},
        "confirmed": {"code": "6", "automatic": True, "family": "CAN"},
    }
    assert adapter not in repr(report)
    assert all("response" not in step for step in report["steps"])
    assert list(candidates(report)) == KNOWN_PIDS


async def test_continuation_clear_never_requests_second_or_third_page() -> None:
    transport = ScriptedTransport(obd_responses("08100000"))
    report = await run_inventory(transport)
    assert report["status"] == "ok"
    assert report["error_code"] is None
    assert transport.commands == [
        "ATI",
        "ATE0",
        "ATL0",
        "ATS0",
        "ATSP0",
        "0100",
        "ATDP",
        "ATDPN",
    ]
    assert transport.connect_calls == 1
    assert not transport.connected
    pages = {page["request_pid"]: page for page in report["obd"]["pages"]}
    assert pages["00"] == {
        "request_pid": "00",
        "range": "01-20",
        "status": "ok",
        "bitmap": "08100000",
    }
    assert pages["20"] == {
        "request_pid": "20",
        "range": "21-40",
        "status": "not_requested",
        "bitmap": None,
    }
    assert report["obd"]["advertised_pids"] == ["05", "0C"]
    assert report["obd"]["unregistered_advertised_pids"] == []
    assert report["obd"]["continuation"] == {
        "first_to_second": False,
        "second_to_third": None,
        "third_page_requested": False,
    }
    by_pid = candidates(report)
    assert by_pid["05"]["support"] == "supported"
    assert by_pid["05"]["reason_code"] == "bit_set"
    assert by_pid["0C"]["support"] == "supported"
    assert by_pid["33"]["support"] == "unsupported"
    assert by_pid["33"]["reason_code"] == "continuation_clear"
    assert all(item["read_status"] == "not_requested" for item in by_pid.values())
    assert all(item["value"] is None for item in by_pid.values())
    assert "0140" not in transport.commands
    assert all(
        not command.startswith("01" + pid)
        for pid in KNOWN_PIDS
        for command in transport.commands
    )


async def test_second_page_is_read_once_and_third_continuation_is_not_followed() -> (
    None
):
    transport = ScriptedTransport(obd_responses("00000001", "00000001"))
    report = await run_inventory(transport)
    assert report["status"] == "ok"
    assert transport.commands.count("0100") == 1
    assert transport.commands.count("0120") == 1
    assert "0140" not in transport.commands
    assert transport.commands == [
        "ATI",
        "ATE0",
        "ATL0",
        "ATS0",
        "ATSP0",
        "0100",
        "0120",
        "ATDP",
        "ATDPN",
    ]
    assert report["obd"]["continuation"] == {
        "first_to_second": True,
        "second_to_third": True,
        "third_page_requested": False,
    }
    pages = {page["request_pid"]: page for page in report["obd"]["pages"]}
    assert pages["00"]["status"] == pages["20"]["status"] == "ok"
    assert pages["20"]["bitmap"] == "00000001"
    assert report["obd"]["advertised_pids"] == []
    assert all(
        item["support"] == "unsupported" and item["reason_code"] == "bit_clear"
        for item in candidates(report).values()
    )


async def test_second_page_pid_33_bit_is_independent_of_first_page() -> None:
    transport = ScriptedTransport(obd_responses("00000001", "00002000"))
    report = await run_inventory(transport)
    assert report["status"] == "ok"
    assert report["obd"]["advertised_pids"] == ["33"]
    by_pid = candidates(report)
    assert by_pid["33"]["support"] == "supported"
    assert by_pid["33"]["reason_code"] == "bit_set"
    assert by_pid["04"]["support"] == "unsupported"
    assert by_pid["04"]["reason_code"] == "bit_clear"
    assert report["obd"]["continuation"] == {
        "first_to_second": True,
        "second_to_third": False,
        "third_page_requested": False,
    }


async def test_first_page_no_data_is_partial_and_stops_all_following_requests() -> None:
    transport = ScriptedTransport(obd_responses(None))
    report = await run_inventory(transport)
    assert report["status"] == "partial"
    assert report["error_code"] == "first_bitmap_unavailable"
    assert transport.commands == ["ATI", "ATE0", "ATL0", "ATS0", "ATSP0", "0100"]
    pages = {page["request_pid"]: page for page in report["obd"]["pages"]}
    assert pages["00"]["status"] == "no_data"
    assert pages["00"]["bitmap"] is None
    assert pages["20"]["status"] == "skipped"
    assert report["obd"]["advertised_pids"] == []
    assert report["obd"]["continuation"] == {
        "first_to_second": None,
        "second_to_third": None,
        "third_page_requested": False,
    }
    assert report["protocol"]["confirmed"] is None
    assert all(item["support"] == "unknown" for item in candidates(report).values())
    assert all(
        item["reason_code"] == "first_bitmap_unavailable"
        for item in candidates(report).values()
    )


async def test_second_page_no_data_is_partial_and_does_not_read_scalars() -> None:
    transport = ScriptedTransport(obd_responses("08100001", None))
    config = make_config(operation=Operation.SNAPSHOT)
    report = await run_operation(config, transport, overall_timeout=5.0)
    assert report["status"] == "partial"
    assert report["error_code"] == "second_bitmap_unavailable"
    assert transport.commands == [
        "ATI",
        "ATE0",
        "ATL0",
        "ATS0",
        "ATSP0",
        "0100",
        "0120",
    ]
    pages = {page["request_pid"]: page for page in report["obd"]["pages"]}
    assert pages["00"]["status"] == "ok"
    assert pages["00"]["bitmap"] == "08100001"
    assert pages["20"]["status"] == "no_data"
    assert pages["20"]["bitmap"] is None
    assert report["obd"]["continuation"] == {
        "first_to_second": True,
        "second_to_third": None,
        "third_page_requested": False,
    }
    by_pid = candidates(report)
    assert by_pid["05"]["support"] == "supported"
    assert by_pid["05"]["read_status"] == "not_attempted"
    assert by_pid["0C"]["support"] == "supported"
    assert by_pid["0C"]["read_status"] == "not_attempted"
    assert by_pid["33"]["support"] == "unknown"
    assert by_pid["33"]["reason_code"] == "second_bitmap_unavailable"
    assert by_pid["33"]["read_status"] == "not_attempted"
    assert by_pid["04"]["support"] == "unsupported"
    assert by_pid["04"]["read_status"] == "skipped"
    assert not any(
        command.startswith(("0105", "010C")) for command in transport.commands
    )


@pytest.mark.parametrize(
    ("first", "payload"),
    [
        (
            "two responses",
            b"4100 08100000\r4100 08100000\r>",
        ),
        ("wrong pid", b"4101 08100000\r>"),
        ("wrong length", b"4100 081000\r>"),
        ("wrong mode", b"4200 08100000\r>"),
        ("negative-looking", b"7F0112000000\r>"),
        ("non-hex", b"4100 ZZ100000\r>"),
    ],
)
async def test_invalid_first_bitmap_never_produces_evidence_or_scalar_reads(
    first: str, payload: bytes
) -> None:
    responses = obd_responses("08100000", scalars={"05": "28"})
    responses["0100"] = payload
    transport = ScriptedTransport(responses)
    report = await run_snapshot(transport)
    del first
    assert report["status"] == "error"
    assert report["error_code"] == "protocol_error"
    assert transport.commands == ["ATI", "ATE0", "ATL0", "ATS0", "ATSP0", "0100"]
    assert report["obd"]["advertised_pids"] == []
    pages = {page["request_pid"]: page for page in report["obd"]["pages"]}
    assert pages["00"] == {
        "request_pid": "00",
        "range": "01-20",
        "status": "unknown",
        "bitmap": None,
    }
    assert pages["20"]["status"] == "unknown"
    assert pages["20"]["bitmap"] is None
    assert all(item["support"] == "unknown" for item in candidates(report).values())
    assert all(
        item["read_status"] == "not_attempted" for item in candidates(report).values()
    )


@pytest.mark.parametrize(
    "payload",
    [
        b"4120 00002000\r4120 00002000\r>",
        b"4121 00002000\r>",
        b"4120 000020\r>",
        b"4220 00002000\r>",
        b"4120 ZZ002000\r>",
    ],
)
async def test_invalid_second_bitmap_discards_combined_evidence(
    payload: bytes,
) -> None:
    responses = obd_responses("00000001", "00002000", scalars={"33": "65"})
    responses["0120"] = payload
    transport = ScriptedTransport(responses)
    report = await run_snapshot(transport)
    assert report["status"] == "error"
    assert report["error_code"] == "protocol_error"
    assert transport.commands == [
        "ATI",
        "ATE0",
        "ATL0",
        "ATS0",
        "ATSP0",
        "0100",
        "0120",
    ]
    assert report["obd"]["advertised_pids"] == []
    assert all(
        page["status"] == "unknown" and page["bitmap"] is None
        for page in report["obd"]["pages"]
    )
    assert all(item["support"] == "unknown" for item in candidates(report).values())
    assert "0133" not in transport.commands


@pytest.mark.parametrize(
    ("override", "error_code"),
    [
        ("ATDP", "protocol_error"),
        ("ATDPN", "protocol_error"),
        ("ATDPN_BAD", "protocol_error"),
        ("ATDPN_0", "protocol_error"),
        ("NAME_MISMATCH", "protocol_mismatch"),
        ("CODE_MISMATCH", "protocol_mismatch"),
        ("AUTOMATIC_MISMATCH", "protocol_mismatch"),
    ],
)
async def test_protocol_reply_or_probe_mismatch_stops_before_scalar_reads(
    override: str, error_code: str
) -> None:
    responses = obd_responses(
        "08100000", name="ISO 15765-4 (CAN 11/500)", scalars={"05": "28", "0C": "0000"}
    )
    if override == "ATDP":
        responses["ATDP"] = b"ONE\rTWO\r>"
    elif override == "ATDPN":
        responses["ATDPN"] = b"A6\rA6\r>"
    elif override == "ATDPN_BAD":
        responses["ATDPN"] = prompt_line("A0")
    elif override == "ATDPN_0":
        responses["ATDPN"] = prompt_line("0")
    elif override == "NAME_MISMATCH":
        responses["ATDP"] = prompt_line("OTHER PROTOCOL NAME")
    elif override == "CODE_MISMATCH":
        responses["ATDP"] = prompt_line("ISO 9141-2")
        responses["ATDPN"] = prompt_line("A3")
    else:
        responses["ATDPN"] = prompt_line("6")
    transport = ScriptedTransport(responses)
    report = await run_snapshot(transport)
    assert report["status"] == "error"
    assert report["error_code"] == error_code
    assert transport.commands[:7] == [
        "ATI",
        "ATE0",
        "ATL0",
        "ATS0",
        "ATSP0",
        "0100",
        "ATDP",
    ]
    if override == "ATDP":
        assert len(transport.commands) == 7
    else:
        assert transport.commands[7] == "ATDPN"
    assert "0105" not in transport.commands
    assert "010C" not in transport.commands
    if error_code == "protocol_error":
        assert report["protocol"]["confirmed"] is None
    else:
        assert report["protocol"]["confirmed"] is not None
    assert report["obd"]["pages"][0]["status"] == "ok"
    by_pid = candidates(report)
    assert by_pid["05"]["read_status"] == "not_attempted"


async def test_atsp0_failure_does_not_send_0100_or_scalars() -> None:
    responses = obd_responses("08100000", scalars={"05": "28"})
    responses["ATSP0"] = prompt_line("?")
    transport = ScriptedTransport(responses)
    report = await run_snapshot(transport)
    assert report["status"] == "error"
    assert report["error_code"] == "response_error"
    assert transport.commands == ["ATI", "ATE0", "ATL0", "ATS0", "ATSP0"]
    pages = {page["request_pid"]: page for page in report["obd"]["pages"]}
    assert pages["00"]["status"] == pages["20"]["status"] == "not_requested"
    assert all(item["support"] == "unknown" for item in candidates(report).values())
    assert all(
        item["read_status"] == "not_attempted" for item in candidates(report).values()
    )


async def test_inventory_classifies_all_twelve_known_pids() -> None:
    transport = ScriptedTransport(obd_responses("1E3F8001", "00002000"))
    report = await run_inventory(transport)
    assert report["status"] == "ok"
    assert report["obd"]["advertised_pids"] == KNOWN_PIDS
    assert report["obd"]["unregistered_advertised_pids"] == []
    by_pid = candidates(report)
    assert list(by_pid) == KNOWN_PIDS
    for pid in KNOWN_PIDS:
        assert by_pid[pid]["support"] == "supported"
        assert by_pid[pid]["reason_code"] == "bit_set"
        assert by_pid[pid]["read_status"] == "not_requested"
        assert by_pid[pid]["value"] is None
        assert by_pid[pid]["measured_utc"] is None
        assert by_pid[pid]["elapsed_ms"] is None


async def test_all_unsupported_reasons_and_empty_snapshot_are_distinct() -> None:
    transport = ScriptedTransport(obd_responses("00000000"))
    inventory = await run_inventory(transport)
    assert inventory["status"] == "ok"
    by_pid = candidates(inventory)
    for pid in KNOWN_PIDS[:-1]:
        assert by_pid[pid]["support"] == "unsupported"
        assert by_pid[pid]["reason_code"] == "bit_clear"
        assert by_pid[pid]["read_status"] == "not_requested"
    assert by_pid["33"]["support"] == "unsupported"
    assert by_pid["33"]["reason_code"] == "continuation_clear"
    assert inventory["obd"]["advertised_pids"] == []

    transport = ScriptedTransport(obd_responses("00000000"))
    snapshot = await run_snapshot(transport)
    assert snapshot["status"] == "error"
    assert snapshot["error_code"] == "empty_snapshot"
    assert transport.commands == [
        "ATI",
        "ATE0",
        "ATL0",
        "ATS0",
        "ATSP0",
        "0100",
        "ATDP",
        "ATDPN",
    ]
    assert all(
        item["read_status"] == "skipped" for item in candidates(snapshot).values()
    )


async def test_unknown_advertised_pid_is_listed_but_never_queried() -> None:
    transport = ScriptedTransport(
        obd_responses("88000000", scalars={"01": "00", "05": "28"})
    )
    inventory = await run_inventory(transport)
    assert inventory["status"] == "ok"
    assert inventory["obd"]["advertised_pids"] == ["01", "05"]
    assert inventory["obd"]["unregistered_advertised_pids"] == ["01"]
    assert "0101" not in transport.commands
    assert not any(
        command.startswith("01") and command not in {"0100"}
        for command in transport.commands
    )

    transport = ScriptedTransport(
        obd_responses("88000000", scalars={"01": "00", "05": "28"})
    )
    snapshot = await run_snapshot(transport)
    assert snapshot["status"] == "ok"
    assert transport.commands.count("0105") == 1
    assert "0101" not in transport.commands
    by_pid = candidates(snapshot)
    assert by_pid["05"]["value"] == 0.0
    assert by_pid["05"]["read_status"] == "ok"
    assert by_pid["0C"]["read_status"] == "skipped"
    assert by_pid["33"]["read_status"] == "skipped"


async def test_valid_zero_values_are_numeric_and_read_once_each() -> None:
    transport = ScriptedTransport(
        obd_responses("08100000", scalars={"05": "28", "0C": "0000"})
    )
    report = await run_snapshot(transport)
    assert report["status"] == "ok"
    assert report["error_code"] is None
    assert transport.commands == [
        "ATI",
        "ATE0",
        "ATL0",
        "ATS0",
        "ATSP0",
        "0100",
        "ATDP",
        "ATDPN",
        "0105",
        "010C",
    ]
    by_pid = candidates(report)
    for pid, unit in (("05", "°C"), ("0C", "rpm")):
        item = by_pid[pid]
        assert item["support"] == "supported"
        assert item["read_status"] == "ok"
        assert item["unit"] == unit
        assert item["value"] == 0.0
        assert item["value"] is not None
        assert type(item["value"]) is float
        assert item["measured_utc"].endswith("Z")
        assert datetime.fromisoformat(item["measured_utc"]).tzinfo is not None
        assert item["elapsed_ms"] >= 0
    assert all(
        by_pid[pid]["read_status"] == "skipped" and by_pid[pid]["value"] is None
        for pid in KNOWN_PIDS
        if pid not in {"05", "0C"}
    )


async def test_snapshot_all_twelve_decoders_in_table_order() -> None:
    payloads = {
        "04": "66",
        "05": "5A",
        "06": "B4",
        "07": "40",
        "0B": "64",
        "0C": "0FA0",
        "0D": "50",
        "0E": "9C",
        "0F": "23",
        "10": "01F4",
        "11": "FF",
        "33": "65",
    }
    expected = {
        "04": 40.0,
        "05": 50.0,
        "06": 40.625,
        "07": -50.0,
        "0B": 100.0,
        "0C": 1000.0,
        "0D": 80.0,
        "0E": 14.0,
        "0F": -5.0,
        "10": 5.0,
        "11": 100.0,
        "33": 101.0,
    }
    units = {
        "04": "%",
        "05": "°C",
        "06": "%",
        "07": "%",
        "0B": "kPa",
        "0C": "rpm",
        "0D": "km/h",
        "0E": "deg",
        "0F": "°C",
        "10": "g/s",
        "11": "%",
        "33": "kPa",
    }
    transport = ScriptedTransport(
        obd_responses("1E3F8001", "00002000", scalars=payloads)
    )
    report = await run_snapshot(transport)
    assert report["status"] == "ok"
    assert report["protocol"]["confirmed"] == {
        "code": "6",
        "automatic": True,
        "family": "CAN",
    }
    scalar_commands = transport.commands[9:]
    assert scalar_commands == [
        command_for(transport, int(pid, 16)) for pid in KNOWN_PIDS
    ]
    assert len(set(scalar_commands)) == len(scalar_commands) == 12
    by_pid = candidates(report)
    for pid in KNOWN_PIDS:
        item = by_pid[pid]
        assert item["unit"] == units[pid]
        assert item["read_status"] == "ok"
        assert item["value"] == pytest.approx(expected[pid], rel=0, abs=1e-12)
        assert item["value"] == expected[pid]
        assert item["measured_utc"] is not None
        assert item["elapsed_ms"] >= 0
    for step in report["steps"]:
        assert set(step) == {
            "phase",
            "command",
            "status",
            "error_code",
            "completed_utc",
            "elapsed_ms",
        }
        assert step["elapsed_ms"] >= 0
        assert datetime.fromisoformat(step["completed_utc"]).tzinfo is not None


async def test_no_data_mid_snapshot_preserves_previous_value_and_stops() -> None:
    responses = obd_responses("08180000", scalars={"05": "28", "0D": "50"})
    responses["010C"] = prompt_line("NO DATA")
    transport = ScriptedTransport(responses)
    report = await run_snapshot(transport)
    assert report["status"] == "partial"
    assert report["error_code"] == "obd_pid_no_data"
    assert transport.commands == [
        "ATI",
        "ATE0",
        "ATL0",
        "ATS0",
        "ATSP0",
        "0100",
        "ATDP",
        "ATDPN",
        "0105",
        "010C",
    ]
    by_pid = candidates(report)
    assert by_pid["05"]["read_status"] == "ok"
    assert by_pid["05"]["value"] == 0.0
    assert by_pid["0C"]["read_status"] == "no_data"
    assert by_pid["0C"]["value"] is None
    assert by_pid["0C"]["measured_utc"] is not None
    assert by_pid["0D"]["support"] == "supported"
    assert by_pid["0D"]["read_status"] == "not_attempted"
    assert by_pid["0D"]["value"] is None


async def test_no_data_on_first_scalar_is_error_without_previous_result() -> None:
    responses = obd_responses("08180000", scalars={"0C": "0000", "0D": "50"})
    responses["0105"] = prompt_line("NO DATA")
    transport = ScriptedTransport(responses)
    report = await run_snapshot(transport)
    assert report["status"] == "error"
    assert report["error_code"] == "obd_pid_no_data"
    assert transport.commands[-1] == "0105"
    assert "010C" not in transport.commands
    by_pid = candidates(report)
    assert by_pid["05"]["read_status"] == "no_data"
    assert by_pid["05"]["value"] is None
    assert by_pid["0C"]["read_status"] == "not_attempted"
    assert by_pid["0D"]["read_status"] == "not_attempted"


async def test_invalid_scalar_reply_marks_error_and_stops() -> None:
    responses = obd_responses("08180000", scalars={"05": "28", "0D": "50"})
    responses["010C"] = b"410C0000\r410C0000\r>"
    transport = ScriptedTransport(responses)
    report = await run_snapshot(transport)
    assert report["status"] == "partial"
    assert report["error_code"] == "protocol_error"
    assert transport.commands[-2:] == ["0105", "010C"]
    by_pid = candidates(report)
    assert by_pid["05"]["value"] == 0.0
    assert by_pid["0C"]["read_status"] == "error"
    assert by_pid["0C"]["value"] is None
    assert by_pid["0D"]["read_status"] == "not_attempted"
    assert "010D" not in transport.commands


async def test_cleanup_failure_after_success_preserves_values_and_never_reports_ok() -> (
    None
):
    transport = ScriptedTransport(
        obd_responses("08100000", scalars={"05": "28", "0C": "0000"}),
        close_error=TransportError("PRIVATE-CLOSE-MARKER"),
    )
    report = await run_snapshot(transport)
    assert report["status"] == "error"
    assert report["error_code"] == "cleanup_failed"
    assert report["cleanup_error"] == "cleanup_failed"
    assert candidates(report)["05"]["value"] == 0.0
    assert candidates(report)["0C"]["value"] == 0.0
    assert "PRIVATE-CLOSE-MARKER" not in repr(report)
    assert not transport.connected


async def test_primary_no_data_survives_cleanup_failure() -> None:
    responses = obd_responses("08180000", scalars={"05": "28", "0D": "50"})
    responses["010C"] = prompt_line("NO DATA")
    transport = ScriptedTransport(
        responses, close_error=TransportError("PRIVATE-CLOSE-MARKER")
    )
    report = await run_snapshot(transport)
    assert report["status"] == "partial"
    assert report["error_code"] == "obd_pid_no_data"
    assert report["cleanup_error"] == "cleanup_failed"
    assert candidates(report)["05"]["value"] == 0.0
    assert candidates(report)["0C"]["read_status"] == "no_data"
    assert "PRIVATE-CLOSE-MARKER" not in repr(report)


async def test_report_times_are_utc_and_monotonic_duration_is_finite() -> None:
    transport = ScriptedTransport(
        obd_responses("08100000", scalars={"05": "28", "0C": "0000"})
    )
    report = await run_snapshot(transport)
    for key in ("started_utc", "ended_utc"):
        assert report[key].endswith("Z")
        parsed = datetime.fromisoformat(report[key])
        assert parsed.tzinfo == UTC
    assert report["ended_utc"] >= report["started_utc"]
    assert report["elapsed_ms"] >= 0
    assert report["run_id"]
