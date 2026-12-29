"""CLI-02: adapter ownership, initialization order, and fail-closed setup."""

import pytest
from test_hardware_cli_support import (
    DEFAULT_ADAPTER,
    ScriptedTransport,
    adapter_responses,
    make_config,
    prompt_line,
)

from subaru_mcp.exceptions import TransportError
from subaru_mcp.hardware.runner import run_operation

pytestmark = pytest.mark.asyncio


def inventory_responses(
    adapter: str = DEFAULT_ADAPTER, *, second_page: bool = False
) -> dict[str, bytes]:
    responses = adapter_responses(adapter)
    first = "08100001" if second_page else "08100000"
    responses["0100"] = prompt_line(f"4100 {first}")
    responses["0120"] = prompt_line("4120 00000000")
    return responses


async def test_adapter_sequence_is_exact_and_steps_are_safe() -> None:
    transport = ScriptedTransport(inventory_responses("MULTILINE-ADAPTER\nSECOND-LINE"))
    config = make_config(adapter="MULTILINE-ADAPTER\nSECOND-LINE")
    report = await run_operation(config, transport)
    assert report["status"] == "ok"
    assert report["last_phase"] == "complete"
    assert transport.connect_calls == 1
    assert not transport.connected
    assert transport.commands[:8] == [
        "ATI",
        "ATE0",
        "ATL0",
        "ATS0",
        "ATSP0",
        "0100",
        "ATDP",
        "ATDPN",
    ]
    first_four = report["steps"][:4]
    assert [step["phase"] for step in first_four] == ["ATI", "ATE0", "ATL0", "ATS0"]
    assert [step["command"] for step in first_four] == [
        "ATI",
        "ATE0",
        "ATL0",
        "ATS0",
    ]
    assert all(step["status"] == "ok" for step in first_four)
    assert all(step["error_code"] is None for step in first_four)
    assert all(step["elapsed_ms"] >= 0 for step in first_four)
    assert all(step["completed_utc"].endswith("Z") for step in first_four)
    assert "MULTILINE-ADAPTER" not in repr(report)


async def test_ati_mismatch_stops_before_adapter_configuration_or_ecu() -> None:
    responses = inventory_responses("DIFFERENT-ADAPTER")
    transport = ScriptedTransport(responses)
    report = await run_operation(make_config(), transport)
    assert report["status"] == "error"
    assert report["error_code"] == "adapter_mismatch"
    assert report["last_phase"] == "ATI"
    assert transport.commands == ["ATI"]
    assert transport.connect_calls == 1
    assert not transport.connected
    assert report["steps"] == [
        {
            **report["steps"][0],
            "phase": "ATI",
            "command": "ATI",
            "status": "error",
            "error_code": "adapter_mismatch",
        }
    ]
    assert report["protocol"]["confirmed"] is None
    assert all(page["status"] == "not_requested" for page in report["obd"]["pages"])
    assert all(
        candidate["read_status"] == "not_requested"
        for candidate in report["obd"]["candidates"]
    )


async def test_error_line_for_ati_stops_immediately() -> None:
    responses = inventory_responses()
    responses["ATI"] = prompt_line("?")
    transport = ScriptedTransport(responses)
    report = await run_operation(make_config(), transport)
    assert report["status"] == "error"
    assert report["error_code"] == "response_error"
    assert transport.commands == ["ATI"]
    assert report["steps"][0]["status"] == "error"
    assert report["steps"][0]["error_code"] == "response_error"


@pytest.mark.parametrize(
    ("command", "prefix"),
    [
        ("ATE0", ["ATI", "ATE0"]),
        ("ATL0", ["ATI", "ATE0", "ATL0"]),
        ("ATS0", ["ATI", "ATE0", "ATL0", "ATS0"]),
    ],
)
async def test_non_ok_adapter_reply_stops_exact_sequence(
    command: str, prefix: list[str]
) -> None:
    responses = inventory_responses()
    responses[command] = prompt_line("NO")
    transport = ScriptedTransport(responses)
    report = await run_operation(make_config(), transport)
    assert report["status"] == "error"
    assert report["error_code"] == "adapter_not_ok"
    assert report["last_phase"] == command
    assert transport.commands == prefix
    assert report["steps"][-1]["command"] == command
    assert report["steps"][-1]["status"] == "error"
    assert report["steps"][-1]["error_code"] == "adapter_not_ok"
    assert "ATSP0" not in transport.commands
    assert report["obd"]["pages"][0]["status"] == "not_requested"


@pytest.mark.parametrize(
    ("command", "prefix"),
    [
        ("ATE0", ["ATI", "ATE0"]),
        ("ATL0", ["ATI", "ATE0", "ATL0"]),
        ("ATS0", ["ATI", "ATE0", "ATL0", "ATS0"]),
    ],
)
async def test_adapter_error_line_stops_exact_sequence(
    command: str, prefix: list[str]
) -> None:
    responses = inventory_responses()
    responses[command] = prompt_line("?")
    transport = ScriptedTransport(responses)
    report = await run_operation(make_config(), transport)
    assert report["status"] == "error"
    assert report["error_code"] == "response_error"
    assert report["last_phase"] == command
    assert transport.commands == prefix


async def test_connect_failure_has_no_exchange_and_is_still_closed() -> None:
    transport = ScriptedTransport({}, connect_error=TransportError("PRIVATE-CONNECT"))
    report = await run_operation(make_config(), transport)
    assert report["status"] == "error"
    assert report["error_code"] == "transport_error"
    assert report["last_phase"] == "connect"
    assert transport.connect_calls == 1
    assert transport.commands == []
    assert transport.closed_event.is_set()
    assert report["steps"] == []
    assert "PRIVATE-CONNECT" not in repr(report)
