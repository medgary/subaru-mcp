"""Q2-06–Q2-14 session behavior without a socket or a real adapter."""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Iterable
from dataclasses import replace
from itertools import pairwise
from typing import Any

import pytest
from hardware_qa02_support import (
    SSM_ID,
    FakeClock,
    QueueTransport,
    can_response,
    make_config,
    make_identity,
    padded_can_response,
    single_ssm_script,
)

from subaru_mcp.elm.driver import ElmResponseError
from subaru_mcp.exceptions import TransportDisconnected, TransportTimeout
from subaru_mcp.hardware_qa02.catalog import TRUSTED_BY_ID, registry_for_ids
from subaru_mcp.hardware_qa02.profiles import PROFILE_BY_OPERATION, Operation
from subaru_mcp.hardware_qa02.runner import run_operation
from subaru_mcp.registry.mapping import RomRaiderMappingError
from subaru_mcp.registry.model import ParameterRegistry
from subaru_mcp.ssm.codec import EcuIdentity
from subaru_mcp.ssm.policy import SsmReadPolicy

pytestmark = pytest.mark.asyncio

TOP_LEVEL_KEYS = {
    "schema_version",
    "run_id",
    "stage",
    "operation",
    "engine_state",
    "started_utc",
    "ended_utc",
    "elapsed_ms",
    "status",
    "last_phase",
    "error_code",
    "cleanup_error",
    "checks",
    "plan",
    "samples",
    "summary",
}
SAMPLE_KEYS = {
    "seq",
    "cycle",
    "id",
    "unit",
    "status",
    "raw_u8",
    "value",
    "started_utc",
    "measured_utc",
    "start_offset_ms",
    "end_offset_ms",
    "elapsed_ms",
    "error_code",
}


def a8_commands(operation: Operation) -> list[str]:
    profile = PROFILE_BY_OPERATION[operation]
    return [
        f"A800{TRUSTED_BY_ID[identifier].address:06X}"
        for _ in range(profile.cycles)
        for identifier in profile.ids
    ]


def scripts_for_failure(
    operation: Operation,
    *,
    identity: EcuIdentity | None = None,
) -> QueueTransport:
    return single_ssm_script(operation, identity=identity)


async def test_success_report_is_strict_and_preserves_zero() -> None:
    config = make_config(Operation.ROUGHNESS_4)
    transport = single_ssm_script(
        Operation.ROUGHNESS_4, reads={0xD9: 0x00}, read_duration=0.0
    )
    report = await run_operation(config, transport)
    assert set(report) == TOP_LEVEL_KEYS
    assert report["schema_version"] == "hardware-qa/2"
    assert re.fullmatch(r"[0-9a-f]{32}", report["run_id"])
    assert report["stage"] == "HW-07"
    assert report["operation"] == "roughness-4"
    assert report["engine_state"] == "off"
    assert report["status"] == "ok"
    assert report["last_phase"] == "complete"
    assert report["error_code"] is None
    assert report["cleanup_error"] is None
    assert report["started_utc"].endswith("Z")
    assert report["ended_utc"].endswith("Z")
    assert report["elapsed_ms"] >= 0
    assert report["checks"] == {
        "adapter_match": True,
        "ssm_id_match": True,
        "rom_id_match": True,
        "capabilities_match": True,
        "plan_authorized": True,
    }
    assert report["plan"] == {
        "ids": ["p70"],
        "cycles": 1,
        "interval_ms": 0,
        "planned_count": 1,
        "deadline_s": 60,
        "timeout_s": 1.0,
    }
    assert len(report["samples"]) == 1
    sample = report["samples"][0]
    assert set(sample) == SAMPLE_KEYS
    assert sample["seq"] == 1
    assert sample["cycle"] == 1
    assert sample["id"] == "p70"
    assert sample["unit"] == "misfire count"
    assert sample["status"] == "ok"
    assert sample["raw_u8"] == 0
    assert type(sample["raw_u8"]) is int
    assert sample["value"] == 0.0
    assert sample["error_code"] is None
    assert sample["started_utc"].endswith("Z")
    assert sample["measured_utc"].endswith("Z")
    assert 0 <= sample["start_offset_ms"] <= sample["end_offset_ms"]
    assert sample["elapsed_ms"] >= 0
    assert report["summary"]["planned"] == 1
    assert report["summary"]["attempted"] == 1
    assert report["summary"]["succeeded"] == 1
    assert report["summary"]["failed"] == 0
    assert report["summary"]["not_attempted"] == 0
    assert report["summary"]["overall"]["n"] == 1
    assert report["summary"]["by_id"]["p70"]["n"] == 1
    assert not any(
        marker in json.dumps(report)
        for marker in (
            SSM_ID.hex(),
            config.reference.identity.rom_id.hex(),
            config.host,
            str(config.output),
        )
    )
    assert transport.commands == [
        "ATI",
        "ATE0",
        "ATL0",
        "ATS0",
        "ATSP6",
        "ATCAF1",
        "ATH0",
        "ATSH7E0",
        "ATCRA7E8",
        "AA",
        "A8000000D9",
    ]


@pytest.mark.parametrize("operation", list(Operation))
async def test_all_five_profiles_have_exact_order_limits_and_statistics(
    operation: Operation,
) -> None:
    clock = FakeClock()
    config = make_config(operation)
    transport = single_ssm_script(
        operation,
        fake_clock=clock,
        read_duration=0.02,
    )
    report = await run_operation(config, transport, clock=clock)
    profile = PROFILE_BY_OPERATION[operation]
    assert report["status"] == "ok"
    assert report["last_phase"] == "complete"
    assert report["error_code"] is None
    assert report["cleanup_error"] is None
    assert report["plan"]["ids"] == list(profile.ids)
    assert report["plan"]["cycles"] == profile.cycles
    assert report["plan"]["interval_ms"] == profile.interval_ms
    assert report["plan"]["planned_count"] == profile.planned_count
    assert report["plan"]["deadline_s"] == 60
    assert report["plan"]["timeout_s"] == 1.0
    assert report["engine_state"] == profile.engine_state
    assert report["checks"]["plan_authorized"] is True
    expected = [
        "ATI",
        "ATE0",
        "ATL0",
        "ATS0",
        "ATSP6",
        "ATCAF1",
        "ATH0",
        "ATSH7E0",
        "ATCRA7E8",
        "AA",
        *a8_commands(operation),
    ]
    assert transport.commands == expected
    assert transport.commands.count("AA") == 1
    assert len(report["samples"]) == profile.planned_count
    for index, sample in enumerate(report["samples"]):
        assert set(sample) == SAMPLE_KEYS
        assert sample["seq"] == index + 1
        assert sample["cycle"] == 1 + index // len(profile.ids)
        assert sample["id"] == profile.ids[index % len(profile.ids)]
        assert sample["status"] == "ok"
        assert sample["error_code"] is None
        assert sample["raw_u8"] == 0x12
        assert sample["elapsed_ms"] == pytest.approx(20.0)
        if index:
            previous = report["samples"][index - 1]
            assert sample["start_offset_ms"] >= previous["end_offset_ms"]
            assert (
                sample["start_offset_ms"] - previous["start_offset_ms"]
                >= profile.interval_ms
            )
    expected_sleeps = (
        []
        if profile.planned_count == 1
        else [profile.interval_ms / 1000.0 - 0.02] * (profile.planned_count - 1)
    )
    assert clock.sleeps == pytest.approx(expected_sleeps)
    counts = report["summary"]
    assert counts["planned"] == profile.planned_count
    assert counts["attempted"] == profile.planned_count
    assert counts["succeeded"] == profile.planned_count
    assert counts["failed"] == 0
    assert counts["not_attempted"] == 0
    assert counts["overall"]["n"] == profile.planned_count
    for identifier in profile.ids:
        assert counts["by_id"][identifier]["n"] == profile.cycles
    if profile.planned_count > 1:
        expected_hz = 4.0 if profile.interval_ms == 250 else 2.0
        assert counts["overall"]["effective_hz"] == pytest.approx(expected_hz)


@pytest.mark.parametrize(
    ("case", "identity", "expected"),
    [
        (
            "ssm-id",
            lambda: make_identity(ssm_id=bytes.fromhex("a1b2c4")),
            "identity_mismatch",
        ),
        (
            "rom-id",
            lambda: make_identity(rom_id=bytes.fromhex("0011223345")),
            "identity_mismatch",
        ),
        (
            "unrelated-capability-bit",
            lambda: make_identity(ssm_id=SSM_ID, caps=_caps_with(p63=False)),
            "capabilities_mismatch",
        ),
        (
            "target-capability-bit",
            lambda: make_identity(caps=_caps_with(p70=False)),
            "capabilities_mismatch",
        ),
        (
            "capability-length",
            lambda: make_identity(caps=_caps_with()[:95]),
            "capabilities_mismatch",
        ),
    ],
)
async def test_identity_mismatch_stops_before_any_a8(
    case: str,
    identity: Any,
    expected: str,
) -> None:
    del case
    actual = identity()
    config = make_config(Operation.ROUGHNESS_4)
    transport = single_ssm_script(Operation.ROUGHNESS_4, identity=actual)
    report = await run_operation(config, transport)
    assert report["status"] == "error"
    assert report["last_phase"] == "identity_check"
    assert report["error_code"] == expected
    assert not any(command.startswith("A8") for command in transport.commands)
    assert all(sample["status"] == "not_attempted" for sample in report["samples"])
    assert report["checks"]["adapter_match"] is True
    assert report["checks"]["plan_authorized"] is None
    assert report["summary"]["succeeded"] == 0
    assert report["summary"]["failed"] == 0


def _caps_with(**kwargs: bool) -> bytes:
    from hardware_qa02_support import capabilities

    return capabilities(**kwargs)


@pytest.mark.parametrize("field", ["seq", "cycle", "id", "length", "during_wait"])
async def test_plan_mismatch_blocks_read_and_preserves_summary(
    field: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from subaru_mcp.hardware_qa02 import runner

    original = runner.new_report
    samples: list[dict[str, Any]] = []

    def altered(*args: Any, **kwargs: Any) -> tuple[dict[str, Any], float]:
        nonlocal samples
        report, started = original(*args, **kwargs)
        samples = report["samples"]
        if field == "length":
            samples.pop()
        elif field != "during_wait":
            samples[1][field] = {"id": "p70", "cycle": 2, "seq": 1}[field]
        return report, started

    class ChangedDuringWait(FakeClock):
        async def sleep(self, seconds: float) -> None:
            await super().sleep(seconds)
            if field == "during_wait":
                samples[1]["id"] = "p70"

    monkeypatch.setattr(runner, "new_report", altered)
    op = Operation.ROUGHNESS_ALL
    transport = single_ssm_script(op)
    transport.responses["A8000000D9"] *= 2
    report = await run_operation(make_config(op), transport, clock=ChangedDuringWait())
    expected = ["A8000000D9"] if field == "during_wait" else []
    assert [cmd for cmd in transport.commands if cmd.startswith("A8")] == expected
    assert report["error_code"] == "permission_denied"
    assert report["checks"]["plan_authorized"] is False
    assert report["summary"]["planned"] == 4
    assert report["summary"]["succeeded"] == len(expected)
    assert report["summary"]["not_attempted"] == 4 - len(expected)
    assert [s["id"] for s in report["samples"]] == ["p70", "p63", "p64", "p69"]


async def test_missing_last_policy_entry_blocks_whole_plan() -> None:
    registry = registry_for_ids(("p70", "p63", "p64"))
    identity = make_identity()
    policy = SsmReadPolicy(registry, identity.ssm_id, identity.rom_id)
    config = make_config(Operation.ROUGHNESS_ALL, policy=policy)
    transport = single_ssm_script(Operation.ROUGHNESS_ALL)
    report = await run_operation(config, transport)
    assert report["status"] == "error"
    assert report["last_phase"] == "authorize"
    assert report["error_code"] == "permission_denied"
    assert report["checks"]["plan_authorized"] is False
    assert not any(command.startswith("A8") for command in transport.commands)
    assert report["summary"]["attempted"] == 0
    assert report["summary"]["not_attempted"] == 4


async def test_forged_policy_definition_blocks_whole_plan() -> None:
    identity = make_identity()
    forged = replace(TRUSTED_BY_ID["p70"], address=0x123)
    policy = SsmReadPolicy(
        ParameterRegistry((forged,)),
        identity.ssm_id,
        identity.rom_id,
    )
    config = make_config(Operation.ROUGHNESS_4, policy=policy)
    transport = single_ssm_script(Operation.ROUGHNESS_4)
    report = await run_operation(config, transport)
    assert report["status"] == "error"
    assert report["last_phase"] == "authorize"
    assert report["error_code"] == "permission_denied"
    assert report["checks"]["plan_authorized"] is False
    assert not any(command.startswith("A8") for command in transport.commands)


async def test_failure_after_first_success_is_partial_and_sends_no_next_a8() -> None:
    config = make_config(Operation.ROUGHNESS_ALL)
    transport = single_ssm_script(Operation.ROUGHNESS_ALL, reads={0xD9: 0x11})
    transport.responses["A8000000CE"] = [ElmResponseError("NO DATA")]
    report = await run_operation(config, transport)
    assert report["status"] == "partial"
    assert report["error_code"] == "no_data"
    assert report["last_phase"] == "read"
    assert report["cleanup_error"] is None
    assert report["summary"]["planned"] == 4
    assert report["summary"]["attempted"] == 2
    assert report["summary"]["succeeded"] == 1
    assert report["summary"]["failed"] == 1
    assert report["summary"]["not_attempted"] == 2
    assert [sample["status"] for sample in report["samples"]] == [
        "ok",
        "error",
        "not_attempted",
        "not_attempted",
    ]
    assert report["samples"][0]["raw_u8"] == 0x11
    assert report["samples"][1]["error_code"] == "no_data"
    assert report["samples"][1]["raw_u8"] is None
    assert report["samples"][1]["value"] is None
    assert report["samples"][1]["measured_utc"] is None
    assert transport.commands == [
        "ATI",
        "ATE0",
        "ATL0",
        "ATS0",
        "ATSP6",
        "ATCAF1",
        "ATH0",
        "ATSH7E0",
        "ATCRA7E8",
        "AA",
        "A8000000D9",
        "A8000000CE",
    ]


@pytest.mark.parametrize(
    ("name", "payload", "expected"),
    [
        ("e8-no-byte", b"E8", "invalid_reading"),
        ("e8-extra-byte", b"E8 01 02", "invalid_reading"),
        ("two-replies", b"E8 01\rE8 02", "invalid_reading"),
        ("no-data", ElmResponseError("NO DATA"), "no_data"),
        ("eof", TransportDisconnected("eof"), "disconnected"),
        ("timeout", TransportTimeout("timeout"), "timeout"),
    ],
)
async def test_read_failure_is_terminal_and_source_is_kept(
    name: str,
    payload: Any,
    expected: str,
) -> None:
    del name
    for operation in (Operation.ROUGHNESS_ALL, Operation.TIMING):
        config = make_config(operation)
        transport = single_ssm_script(operation)
        command = a8_commands(operation)[0]
        if isinstance(payload, bytes):
            transport.responses[command] = [contextual_response(payload)]
        else:
            transport.responses[command] = [payload]
        report = await run_operation(config, transport)
        assert report["status"] == "error"
        assert report["last_phase"] == "read"
        assert report["error_code"] == expected
        assert report["samples"][0]["status"] == "error"
        assert report["samples"][0]["error_code"] == expected
        assert report["summary"]["attempted"] == 1
        assert report["summary"]["failed"] == 1
        assert all(item["status"] == "not_attempted" for item in report["samples"][1:])
        a8 = [item for item in transport.commands if item.startswith("A8")]
        assert a8 == [command]
        assert transport.close_calls >= 1


def contextual_response(payload: bytes) -> bytes:
    return payload + b"\r>"


@pytest.mark.parametrize("position", [0, 1, 3])
async def test_conversion_failure_at_first_middle_and_last_read(
    monkeypatch: pytest.MonkeyPatch, position: int
) -> None:
    import subaru_mcp.hardware_qa02.runner as runner_module

    calls = 0
    original = runner_module.convert_value

    def failing(definition: Any, raw: int) -> float:
        nonlocal calls
        if calls == position:
            raise RomRaiderMappingError("bad conversion")
        calls += 1
        return original(definition, raw)

    monkeypatch.setattr(runner_module, "convert_value", failing)
    config = make_config(Operation.ROUGHNESS_ALL)
    transport = single_ssm_script(Operation.ROUGHNESS_ALL)
    report = await run_operation(config, transport)
    assert report["status"] == ("error" if position == 0 else "partial")
    assert report["error_code"] == "conversion_error"
    assert report["last_phase"] == "convert"
    assert report["summary"]["failed"] == 1
    assert report["summary"]["succeeded"] == position
    assert report["samples"][position]["status"] == "error"
    assert report["samples"][position]["error_code"] == "conversion_error"
    assert report["samples"][position]["raw_u8"] is None
    assert report["samples"][position]["value"] is None
    assert (
        len([1 for item in transport.commands if item.startswith("A8")]) == position + 1
    )
    assert transport.close_calls >= 1


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("ati", "adapter_mismatch"),
        ("atl0", "adapter_not_ok"),
        ("negative", "response_error"),
        ("wrong-opcode", "protocol_error"),
        ("truncated", "protocol_error"),
        ("corrupt-padding", "protocol_error"),
    ],
)
async def test_adapter_and_ssm_initialization_failures_never_send_a8(
    case: str,
    expected: str,
) -> None:
    config = make_config(Operation.ROUGHNESS_4)
    transport = single_ssm_script(Operation.ROUGHNESS_4)
    identity = make_identity()
    body = b"\xea" + identity.ssm_id + identity.rom_id + identity.capabilities
    if case == "ati":
        transport.responses["ATI"] = [b"ELM327 v1.6\r>"]
    elif case == "atl0":
        transport.responses["ATL0"] = [b"NO\r>"]
    elif case == "negative":
        transport.responses["ATSP6"] = [b"?\r>"]
    elif case == "wrong-opcode":
        transport.responses["AA"] = [can_response(b"\xeb" + body[1:])]
    elif case == "truncated":
        transport.responses["AA"] = [can_response(body[:8])]
    elif case == "corrupt-padding":
        transport.responses["AA"] = [padded_can_response(body, padding=b"\x01" * 6)]
    report = await run_operation(config, transport)
    assert report["status"] == "error"
    assert report["error_code"] == expected
    assert report["last_phase"] in {"adapter", "ssm_initialize"}
    assert not any(item.startswith("A8") for item in transport.commands)
    assert report["summary"]["attempted"] == 0
    assert all(sample["status"] == "not_attempted" for sample in report["samples"])


async def test_caf1_padded_final_continuation_is_accepted() -> None:
    identity = make_identity()
    body = b"\xea" + identity.ssm_id + identity.rom_id + identity.capabilities
    transport = single_ssm_script(Operation.ROUGHNESS_4)
    transport.responses["AA"] = [padded_can_response(body)]
    report = await run_operation(make_config(Operation.ROUGHNESS_4), transport)
    assert report["status"] == "ok"
    assert report["checks"]["capabilities_match"] is True
    assert transport.commands[-1] == "A8000000D9"


async def test_close_failure_keeps_primary_read_error_and_marks_cleanup() -> None:
    transport = single_ssm_script(Operation.ROUGHNESS_ALL)
    transport.responses["A8000000CE"] = [ElmResponseError("NO DATA")]
    transport.close_errors = [OSError("close failed")]
    report = await run_operation(make_config(Operation.ROUGHNESS_ALL), transport)
    assert report["status"] == "partial"
    assert report["error_code"] == "no_data"
    assert report["last_phase"] == "read"
    assert report["cleanup_error"] == "cleanup_failed"


async def test_overall_deadline_during_write_is_operation_timeout() -> None:
    transport = single_ssm_script(Operation.ROUGHNESS_4)
    transport.write_gate = asyncio.Event()
    report = await run_operation(
        make_config(Operation.ROUGHNESS_4),
        transport,
        overall_timeout=0.05,
    )
    assert report["status"] == "error"
    assert report["last_phase"] == "adapter"
    assert report["error_code"] == "operation_timeout"
    assert transport.commands == []
    assert transport.close_calls >= 1


@pytest.mark.parametrize(
    ("operation", "minimum_ms"),
    [(Operation.TIMING, 250), (Operation.IDLE, 500)],
)
async def test_early_wakeup_respects_intervals_across_cycles(
    operation: Operation, minimum_ms: int
) -> None:
    class EarlyClock(FakeClock):
        async def sleep(self, seconds: float) -> None:
            await super().sleep(seconds - 0.010 if seconds > 0.020 else seconds)

    report = await run_operation(
        make_config(operation), single_ssm_script(operation), clock=EarlyClock()
    )
    starts = [sample["start_offset_ms"] for sample in report["samples"]]
    assert report["status"] == "ok"
    assert min(b - a for a, b in pairwise(starts)) >= minimum_ms


async def test_slow_read_does_not_catch_up_to_fixed_grid() -> None:
    clock = FakeClock()
    transport = single_ssm_script(
        Operation.ROUGHNESS_ALL,
        fake_clock=clock,
        read_duration=0.4,
    )
    report = await run_operation(
        make_config(Operation.ROUGHNESS_ALL),
        transport,
        clock=clock,
    )
    assert report["status"] == "ok"
    samples = report["samples"]
    for index in range(1, len(samples)):
        previous = samples[index - 1]
        assert samples[index]["start_offset_ms"] >= previous["end_offset_ms"]
        assert (
            samples[index]["start_offset_ms"] - previous["start_offset_ms"]
            >= 400.0 - 1e-6
        )
    assert clock.sleeps == []


async def test_overall_deadline_during_connect_is_operation_timeout() -> None:
    transport = single_ssm_script(Operation.ROUGHNESS_4)
    transport.connect_gate = asyncio.Event()
    report = await run_operation(
        make_config(Operation.ROUGHNESS_4),
        transport,
        overall_timeout=0.05,
    )
    assert report["status"] == "error"
    assert report["last_phase"] == "connect"
    assert report["error_code"] == "operation_timeout"
    assert transport.commands == []
    assert transport.close_calls >= 1
    assert report["summary"]["attempted"] == 0


@pytest.mark.parametrize(
    ("failure", "expected"),
    [(TransportDisconnected("eof"), "disconnected"), (b"\xff\r>", "invalid_reading")],
)
async def test_read_error_survives_deadline_during_emergency_close(
    failure: Exception | bytes, expected: str
) -> None:
    op = Operation.ROUGHNESS_ALL
    transport = single_ssm_script(op)
    transport.responses["A8000000D9"] = [failure]
    transport.close_gate = asyncio.Event()
    report = await run_operation(make_config(op), transport, overall_timeout=0.2)
    assert report["error_code"] == report["samples"][0]["error_code"] == expected
    assert report["last_phase"] == "read"
    assert report["cleanup_error"] == "cleanup_failed"
    assert report["summary"]["not_attempted"] == 3
    assert transport.commands[-1] == "A8000000D9"


@pytest.mark.parametrize(
    "close_mode", ["blocked", "prompt", "at_deadline", "late", "late_partial"]
)
async def test_tcp_eof_survives_deadline_inside_tcp_close(
    monkeypatch: pytest.MonkeyPatch, close_mode: str
) -> None:
    from subaru_mcp.transport.tcp import TcpTransport

    partial = close_mode == "late_partial"
    op = Operation.ROUGHNESS_ALL if partial else Operation.ROUGHNESS_4
    script = single_ssm_script(op)
    reader = asyncio.StreamReader()
    commands: list[str] = []
    loop = asyncio.get_running_loop()
    now = loop.time()
    if close_mode != "blocked":
        monkeypatch.setattr(loop, "time", lambda: now)

    class Writer:
        def is_closing(self) -> bool:
            return False

        def write(self, data: bytes) -> None:
            command = data.decode("ascii").strip()
            commands.append(command)
            if command == ("A8000000CE" if partial else "A8000000D9"):
                reader.feed_eof()
            else:
                reader.feed_data(script.responses[command][0])

        async def drain(self) -> None:
            pass

        def close(self) -> None:
            pass

        async def wait_closed(self) -> None:
            nonlocal now
            if close_mode == "blocked":
                await asyncio.Event().wait()
            elif close_mode == "at_deadline":
                now += 60.0
            elif close_mode.startswith("late"):
                # The event loop is delayed. Completion wins before timeout delivery.
                now += 65.0

        @property
        def transport(self) -> Writer:
            return self

        def abort(self) -> None:
            pass

    async def open_stream(*args: object) -> tuple[asyncio.StreamReader, Writer]:
        return reader, Writer()

    monkeypatch.setattr(asyncio, "open_connection", open_stream)
    tcp = TcpTransport("127.0.0.1", 1)
    report = await run_operation(
        make_config(op),
        tcp,
        overall_timeout=0.2 if close_mode == "blocked" else 60,
        clock=FakeClock(),
    )
    assert tcp.close_aborted is (close_mode == "blocked")
    assert report["status"] == ("partial" if partial else "error")
    assert report["last_phase"] == "read"
    assert report["error_code"] == "disconnected"
    assert report["samples"][int(partial)]["error_code"] == "disconnected"
    assert report["cleanup_error"] == (
        None if close_mode == "prompt" else "cleanup_failed"
    )
    reads = [cmd for cmd in commands if cmd.startswith("A8")]
    assert reads == (["A8000000D9", "A8000000CE"] if partial else ["A8000000D9"])
    if partial:
        assert report["samples"][0]["status"] == "ok"
        assert report["summary"]["not_attempted"] == 2


async def test_overall_deadline_during_read_marks_sample_not_success() -> None:
    transport = single_ssm_script(Operation.ROUGHNESS_4)
    transport.responses["A8000000D9"] = [None]
    report = await run_operation(
        make_config(Operation.ROUGHNESS_4),
        transport,
        overall_timeout=0.05,
    )
    assert report["status"] == "error"
    assert report["last_phase"] == "read"
    assert report["error_code"] == "operation_timeout"
    assert report["samples"][0]["status"] == "error"
    assert report["samples"][0]["error_code"] == "operation_timeout"
    assert report["samples"][0]["raw_u8"] is None
    assert report["summary"]["failed"] == 1
    assert report["summary"]["succeeded"] == 0


async def test_overall_deadline_during_wait_stops_without_catch_up() -> None:
    transport = single_ssm_script(Operation.ROUGHNESS_ALL)
    report = await run_operation(
        make_config(Operation.ROUGHNESS_ALL),
        transport,
        overall_timeout=0.08,
    )
    assert report["status"] == "partial"
    assert report["last_phase"] == "wait"
    assert report["error_code"] == "operation_timeout"
    assert report["samples"][0]["status"] == "ok"
    assert all(item["status"] == "not_attempted" for item in report["samples"][1:])
    a8 = [item for item in transport.commands if item.startswith("A8")]
    assert a8 == ["A8000000D9"]


async def test_overall_deadline_during_close_marks_partial_cleanup_failure() -> None:
    transport = single_ssm_script(Operation.ROUGHNESS_4)
    transport.close_gate = asyncio.Event()
    report = await run_operation(
        make_config(Operation.ROUGHNESS_4),
        transport,
        overall_timeout=0.12,
    )
    assert report["status"] == "partial"
    assert report["last_phase"] == "close"
    assert report["error_code"] == "operation_timeout"
    assert report["cleanup_error"] == "cleanup_failed"
    assert report["summary"]["succeeded"] == 1
    assert report["checks"]["plan_authorized"] is True


async def test_external_cancel_during_read_propagates_after_cleanup() -> None:
    transport = single_ssm_script(Operation.ROUGHNESS_4)
    transport.responses["A8000000D9"] = [None]
    task = asyncio.create_task(
        run_operation(make_config(Operation.ROUGHNESS_4), transport)
    )
    await _wait_for_command(transport, "A8000000D9")
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert transport.close_calls >= 1
    assert transport.connected is False


async def test_external_cancel_during_wait_does_not_start_next_read() -> None:
    transport = single_ssm_script(Operation.ROUGHNESS_ALL)
    task = asyncio.create_task(
        run_operation(make_config(Operation.ROUGHNESS_ALL), transport)
    )
    await _wait_for_command(transport, "A8000000D9")
    await asyncio.sleep(0.02)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert [item for item in transport.commands if item.startswith("A8")] == [
        "A8000000D9"
    ]
    assert transport.close_calls >= 1


async def test_external_cancel_during_aa_propagates() -> None:
    transport = single_ssm_script(Operation.ROUGHNESS_4)
    transport.responses["AA"] = [None]
    task = asyncio.create_task(
        run_operation(make_config(Operation.ROUGHNESS_4), transport)
    )
    await _wait_for_command(transport, "AA")
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not any(item.startswith("A8") for item in transport.commands)
    assert transport.close_calls >= 1


async def _wait_for_command(
    transport: QueueTransport, command: str, *, timeout: float = 2.0
) -> None:
    started = time.monotonic()
    while command not in transport.commands:
        if time.monotonic() - started > timeout:
            raise AssertionError("command was not sent")
        await asyncio.sleep(0.001)


def _iter_ids(items: Iterable[str]) -> list[str]:
    return list(items)
