"""CLI-08 and CLI-09: SSM2 CAN and K-Line identity sessions."""

import pytest
from test_hardware_cli_support import (
    ScriptedTransport,
    adapter_responses,
    can_response,
    kline_response,
    make_config,
    prompt_line,
)

from subaru_mcp.exceptions import TransportError
from subaru_mcp.hardware.config import Operation, ProbeProtocol
from subaru_mcp.hardware.runner import run_operation

pytestmark = pytest.mark.asyncio

SSM_ID = bytes((0x01, 0x23, 0x45))
ROM_ID = bytes((0x10, 0x20, 0x30, 0x40, 0x50))
SMALL_CAPABILITIES = b"\xaa\xbb"


def can_responses(
    *,
    body: bytes | None = None,
    capabilities: bytes = SMALL_CAPABILITIES,
) -> dict[str, bytes]:
    identity = b"\xea" + SSM_ID + ROM_ID + capabilities
    responses = adapter_responses()
    responses.update(
        {
            "ATSP6": prompt_line("OK"),
            "ATCAF1": prompt_line("OK"),
            "ATH0": prompt_line("OK"),
            "ATSH7E0": prompt_line("OK"),
            "ATCRA7E8": prompt_line("OK"),
            "AA": can_response(identity if body is None else body),
        }
    )
    return responses


def kline_responses(
    *,
    body: bytes | None = None,
    capabilities: bytes = SMALL_CAPABILITIES,
    override_frame: bytes | None = None,
) -> dict[str, bytes]:
    identity = b"\xff" + SSM_ID + ROM_ID + capabilities
    responses = adapter_responses(protocol="3")
    responses.update(
        {
            "ATSP3": prompt_line("OK"),
            "ATIB48": prompt_line("OK"),
            "ATH1": prompt_line("OK"),
            "ATBI": prompt_line("OK"),
            "ATSH8010F0": prompt_line("OK"),
            "01BF": kline_response(identity if body is None else body)
            if override_frame is None
            else prompt_line(override_frame.hex(" ").upper()),
        }
    )
    return responses


def ssm_config(protocol: ProbeProtocol, confirmation: str):
    return make_config(
        operation=Operation.SSM_ID,
        protocol=protocol,
        confirm_ssm=confirmation,
    )


def kline_frame(
    body: bytes,
    *,
    header: bytes = b"\x80\xf0\x10",
    length: int | None = None,
    checksum_delta: int = 0,
) -> bytes:
    frame = header + bytes((len(body) if length is None else length,)) + body
    return frame + bytes(((sum(frame) + checksum_delta) & 0xFF,))


async def test_ssm_can_exact_handshake_identity_and_no_reads() -> None:
    transport = ScriptedTransport(can_responses())
    report = await run_operation(
        ssm_config(ProbeProtocol("CAN", "6", True, "CAN"), "can"), transport
    )
    assert report["status"] == "ok"
    assert report["error_code"] is None
    assert report["cleanup_error"] is None
    assert report["last_phase"] == "complete"
    assert report["obd"] is None
    assert report["protocol"]["confirmed"] is None
    assert report["ssm"] is not None
    assert list(report["ssm"]) == [
        "transport",
        "ssm_id",
        "rom_id",
        "capabilities",
        "capabilities_length",
        "measured_utc",
        "elapsed_ms",
    ]
    ssm = report["ssm"]
    assert ssm["transport"] == "can"
    assert ssm["ssm_id"] == "012345"
    assert ssm["rom_id"] == "1020304050"
    assert ssm["capabilities"] == "aabb"
    assert ssm["capabilities_length"] == 2
    assert ssm["measured_utc"].endswith("Z")
    assert ssm["elapsed_ms"] >= 0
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
    ]
    assert transport.connect_calls == 1
    assert not transport.connected
    assert transport.commands.count("AA") == 1
    assert "0100" not in transport.commands
    assert not any(command.startswith("A8") for command in transport.commands)


async def test_ssm_can_empty_capabilities_are_present_as_zero_length() -> None:
    transport = ScriptedTransport(can_responses(capabilities=b""))
    report = await run_operation(
        ssm_config(ProbeProtocol("CAN", "6", True, "CAN"), "can"), transport
    )
    assert report["status"] == "ok"
    assert report["ssm"]["capabilities"] == ""
    assert report["ssm"]["capabilities_length"] == 0
    assert report["ssm"]["capabilities"] is not None
    assert report["ssm"]["capabilities_length"] is not None


@pytest.mark.parametrize("code", ["3", "4", "5"])
async def test_ssm_kline_exact_handshake_and_checksum_validation(code: str) -> None:
    protocol = ProbeProtocol("ISO 9141-2", code, True, "K-Line")
    transport = ScriptedTransport(kline_responses())
    report = await run_operation(ssm_config(protocol, "kline"), transport)
    assert report["status"] == "ok"
    assert report["obd"] is None
    assert report["protocol"]["confirmed"] is None
    ssm = report["ssm"]
    assert ssm["transport"] == "kline"
    assert ssm["ssm_id"] == "012345"
    assert ssm["rom_id"] == "1020304050"
    assert ssm["capabilities"] == "aabb"
    assert ssm["capabilities_length"] == 2
    assert ssm["measured_utc"].endswith("Z")
    assert ssm["elapsed_ms"] >= 0
    assert transport.commands == [
        "ATI",
        "ATE0",
        "ATL0",
        "ATS0",
        "ATSP3",
        "ATIB48",
        "ATH1",
        "ATBI",
        "ATSH8010F0",
        "01BF",
    ]
    assert transport.commands.count("01BF") == 1
    assert "ATSP0" not in transport.commands
    assert "0100" not in transport.commands
    assert not any(command.startswith("A8") for command in transport.commands)


async def test_ssm_kline_empty_capabilities_are_explicit() -> None:
    protocol = ProbeProtocol("ISO 9141-2", "3", True, "K-Line")
    transport = ScriptedTransport(kline_responses(capabilities=b""))
    report = await run_operation(ssm_config(protocol, "kline"), transport)
    assert report["status"] == "ok"
    assert report["ssm"]["capabilities"] == ""
    assert report["ssm"]["capabilities_length"] == 0


@pytest.mark.parametrize(
    "body",
    [
        b"\xeb" + SSM_ID + ROM_ID + SMALL_CAPABILITIES,
        b"\xea" + SSM_ID + ROM_ID[:4],
    ],
)
async def test_malformed_can_identity_fails_without_reads_or_fallback(
    body: bytes,
) -> None:
    transport = ScriptedTransport(can_responses(body=body))
    report = await run_operation(
        ssm_config(ProbeProtocol("CAN", "6", True, "CAN"), "can"), transport
    )
    assert report["status"] == "error"
    assert report["error_code"] == "protocol_error"
    assert report["ssm"]["ssm_id"] is None
    assert report["ssm"]["rom_id"] is None
    assert report["ssm"]["capabilities"] is None
    assert report["ssm"]["capabilities_length"] is None
    assert report["ssm"]["transport"] == "can"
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
    ]
    assert not any(command.startswith("A8") for command in transport.commands)
    assert not transport.connected


@pytest.mark.parametrize(
    "override_frame",
    [
        kline_frame(b"\xfe" + SSM_ID + ROM_ID + SMALL_CAPABILITIES),
        kline_frame(b"\xff" + SSM_ID + ROM_ID + SMALL_CAPABILITIES, checksum_delta=1),
        kline_frame(
            b"\xff" + SSM_ID + ROM_ID + SMALL_CAPABILITIES, header=b"\x80\x10\xf0"
        ),
        kline_frame(b"\xff" + SSM_ID + ROM_ID + SMALL_CAPABILITIES, length=12),
        kline_frame(b"\xff" + SSM_ID + ROM_ID + SMALL_CAPABILITIES)[:-1],
        b"\x80\xf0\x10\x00\xff",
    ],
    ids=[
        "wrong-opcode",
        "wrong-checksum",
        "wrong-direction",
        "wrong-length",
        "truncated-frame",
        "short-frame",
    ],
)
async def test_malformed_kline_frame_fails_without_reads_or_fallback(
    override_frame: bytes,
) -> None:
    protocol = ProbeProtocol("ISO 9141-2", "3", True, "K-Line")
    transport = ScriptedTransport(kline_responses(override_frame=override_frame))
    report = await run_operation(ssm_config(protocol, "kline"), transport)
    assert report["status"] == "error"
    assert report["error_code"] == "protocol_error"
    assert report["ssm"]["ssm_id"] is None
    assert report["ssm"]["rom_id"] is None
    assert report["ssm"]["capabilities_length"] is None
    assert report["ssm"]["transport"] == "kline"
    assert transport.commands == [
        "ATI",
        "ATE0",
        "ATL0",
        "ATS0",
        "ATSP3",
        "ATIB48",
        "ATH1",
        "ATBI",
        "ATSH8010F0",
        "01BF",
    ]
    assert not any(command.startswith("A8") for command in transport.commands)
    assert "0100" not in transport.commands
    assert not transport.connected


async def test_ssm_error_messages_and_raw_frames_are_not_reported() -> None:
    marker = "PRIVATE-SSM-MARKER"
    transport = ScriptedTransport(
        can_responses(),
    )

    async def fail_on_write(data: bytes) -> None:
        if data == b"AA\r":
            raise RuntimeError(marker)
        await ScriptedTransport.write(transport, data)

    transport.write = fail_on_write  # type: ignore[method-assign]
    report = await run_operation(
        ssm_config(ProbeProtocol("CAN", "6", True, "CAN"), "can"), transport
    )
    assert report["status"] == "error"
    assert report["error_code"] == "internal_error"
    assert marker not in repr(report)
    assert report["ssm"]["ssm_id"] is None
    assert not transport.connected


async def test_ssm_has_no_obd_commands_after_success() -> None:
    transport = ScriptedTransport(can_responses())
    report = await run_operation(
        ssm_config(ProbeProtocol("CAN", "6", True, "CAN"), "can"), transport
    )
    assert report["status"] == "ok"
    assert not any(
        command in {"ATSP0", "0100", "0120", "0140", "ATDP", "ATDPN"}
        for command in transport.commands
    )
    assert not any(
        command.startswith(("010", "011", "012", "013"))
        for command in transport.commands[4:]
    )


async def test_ssm_cleanup_failure_preserves_identity_without_reporting_ok() -> None:
    transport = ScriptedTransport(
        can_responses(),
        close_error=TransportError("PRIVATE-SSM-CLOSE-MARKER"),
    )
    report = await run_operation(
        ssm_config(ProbeProtocol("CAN", "6", True, "CAN"), "can"), transport
    )
    assert report["status"] == "error"
    assert report["error_code"] == "cleanup_failed"
    assert report["cleanup_error"] == "cleanup_failed"
    assert report["ssm"]["ssm_id"] == "012345"
    assert report["ssm"]["rom_id"] == "1020304050"
    assert "PRIVATE-SSM-CLOSE-MARKER" not in repr(report)
    assert not transport.connected


async def test_ssm_first_close_failure_survives_second_successful_close() -> None:
    transport = ScriptedTransport(
        can_responses(),
        close_errors=[TransportError("PRIVATE-SSM-FIRST-CLOSE-MARKER")],
    )
    report = await run_operation(
        ssm_config(ProbeProtocol("CAN", "6", True, "CAN"), "can"), transport
    )
    assert report["status"] == "error"
    assert report["error_code"] == "cleanup_failed"
    assert report["last_phase"] == "close"
    assert report["cleanup_error"] == "cleanup_failed"
    assert report["ssm"]["ssm_id"] == "012345"
    assert report["ssm"]["rom_id"] == "1020304050"
    assert transport.close_outcomes == ["TransportError", "ok"]
    assert transport.close_calls == 2
    assert "PRIVATE-SSM-FIRST-CLOSE-MARKER" not in repr(report)
    assert not transport.connected


async def test_ssm_primary_error_survives_cleanup_failure() -> None:
    transport = ScriptedTransport(
        can_responses(body=b"\xeb" + SSM_ID + ROM_ID + SMALL_CAPABILITIES),
        close_error=TransportError("PRIVATE-SSM-CLOSE-MARKER"),
    )
    report = await run_operation(
        ssm_config(ProbeProtocol("CAN", "6", True, "CAN"), "can"), transport
    )
    assert report["status"] == "error"
    assert report["error_code"] == "protocol_error"
    assert report["cleanup_error"] == "cleanup_failed"
    assert report["ssm"]["ssm_id"] is None
    assert "PRIVATE-SSM-CLOSE-MARKER" not in repr(report)
    assert not transport.connected


async def test_kline_transport_is_only_selected_for_codes_3_to_5() -> None:
    for code in ("3", "4", "5"):
        transport = ScriptedTransport(kline_responses())
        protocol = ProbeProtocol("ISO 9141-2", code, True, "K-Line")
        report = await run_operation(ssm_config(protocol, "kline"), transport)
        assert report["ssm"]["transport"] == "kline"
        assert transport.commands[4] == "ATSP3"
        assert "ATSP6" not in transport.commands
