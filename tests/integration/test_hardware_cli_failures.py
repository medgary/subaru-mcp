"""CLI-10 and CLI-11: timeouts, EOF, connect, publication race, and privacy."""

from typing import Any

import pytest
from hardware_cli_helpers import (
    CLOSE,
    STALL,
    ScriptedElmServer,
    closed_port,
    external_tempdir,
    hardware_args,
    obd_script,
    read_json,
    run_hardware,
    write_probe_report,
)

pytestmark = pytest.mark.asyncio

INCOMPLETE = "Hardware QA did not complete successfully.\n"
PUBLICATION_FAILED = (
    "Hardware QA report publication failed; the operation may have run.\n"
)
PREFLIGHT_FAILED = (
    "Hardware QA report publication is unavailable; no adapter connection was opened.\n"
)


async def test_read_timeout_subprocess_exits_one_without_retry() -> None:
    script = obd_script("08180000", scalars={"05": "28", "0D": "50"})
    script["010C"] = STALL
    async with ScriptedElmServer(script) as server:
        with external_tempdir() as directory:
            controls = directory / "controls"
            artifacts = directory / "artifacts"
            controls.mkdir()
            artifacts.mkdir()
            probe = write_probe_report(controls, server.port)
            output = artifacts / "snapshot.json"
            result = await run_hardware(
                hardware_args(
                    "snapshot",
                    port=server.port,
                    report=probe,
                    output=output,
                    timeout="0.2",
                ),
                timeout=10.0,
            )
            assert result.returncode == 1
            assert result.stdout == ""
            assert result.stderr == INCOMPLETE
            assert server.commands == [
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
            assert server.connections == 1
            report = read_json(output)
            assert report["status"] == "partial"
            assert report["error_code"] == "timeout"
            candidates = {
                candidate["pid"]: candidate for candidate in report["obd"]["candidates"]
            }
            assert candidates["05"]["value"] == 0.0
            assert candidates["0C"]["read_status"] == "error"
            assert candidates["0D"]["read_status"] == "not_attempted"


async def test_eof_subprocess_exits_one_without_reconnect() -> None:
    script = obd_script("08180000", scalars={"05": "28", "0D": "50"})
    script["010C"] = CLOSE
    async with ScriptedElmServer(script) as server:
        with external_tempdir() as directory:
            controls = directory / "controls"
            artifacts = directory / "artifacts"
            controls.mkdir()
            artifacts.mkdir()
            probe = write_probe_report(controls, server.port)
            output = artifacts / "snapshot.json"
            result = await run_hardware(
                hardware_args("snapshot", port=server.port, report=probe, output=output)
            )
            assert result.returncode == 1
            assert result.stdout == ""
            assert result.stderr == INCOMPLETE
            assert server.commands == [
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
            assert server.connections == 1
            report = read_json(output)
            assert report["status"] == "partial"
            assert report["error_code"] == "disconnected"
            candidates = {
                candidate["pid"]: candidate for candidate in report["obd"]["candidates"]
            }
            assert candidates["05"]["value"] == 0.0
            assert candidates["0C"]["read_status"] == "error"
            assert candidates["0D"]["read_status"] == "not_attempted"


async def test_connect_failure_exits_one_with_error_report() -> None:
    with external_tempdir() as directory:
        controls = directory / "controls"
        artifacts = directory / "artifacts"
        controls.mkdir()
        artifacts.mkdir()
        port = await closed_port()
        probe = write_probe_report(controls, port)
        output = artifacts / "inventory.json"
        result = await run_hardware(
            hardware_args(
                "inventory",
                port=port,
                report=probe,
                output=output,
                timeout="0.5",
            )
        )
        assert result.returncode == 1
        assert result.stdout == ""
        assert result.stderr == INCOMPLETE
        report = read_json(output)
        assert report["status"] == "error"
        assert report["error_code"] in {"timeout", "transport_error"}
        assert report["last_phase"] == "connect"
        assert report["steps"] == []
        assert list(artifacts.iterdir()) == [output]


async def test_publication_race_after_preflight_preserves_existing_file() -> None:
    with external_tempdir() as directory:
        controls = directory / "controls"
        artifacts = directory / "artifacts"
        controls.mkdir()
        artifacts.mkdir()
        output = artifacts / "raced.json"
        created_by_server = False

        def race(command: str) -> None:
            nonlocal created_by_server
            if command == "ATI" and not created_by_server:
                output.write_text("sentinel", encoding="utf-8")
                created_by_server = True

        async with ScriptedElmServer(obd_script("08100000"), on_command=race) as server:
            probe = write_probe_report(controls, server.port)
            result = await run_hardware(
                hardware_args(
                    "inventory",
                    port=server.port,
                    report=probe,
                    output=output,
                )
            )
            assert result.returncode == 1
            assert result.stdout == ""
            assert result.stderr == PUBLICATION_FAILED
            assert created_by_server
            assert output.read_text(encoding="utf-8") == "sentinel"
            assert list(artifacts.iterdir()) == [output]
            assert server.connections == 1
            assert server.commands == [
                "ATI",
                "ATE0",
                "ATL0",
                "ATS0",
                "ATSP0",
                "0100",
                "ATDP",
                "ATDPN",
            ]


async def test_preflight_failure_occurs_before_tcp(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from subaru_mcp.hardware import publication
    from subaru_mcp.hardware.cli import main

    async with ScriptedElmServer(obd_script("08100000")) as server:
        with external_tempdir() as directory:
            controls = directory / "controls"
            artifacts = directory / "artifacts"
            controls.mkdir()
            artifacts.mkdir()
            probe = write_probe_report(controls, server.port)
            output = artifacts / "inventory.json"
            arguments = hardware_args(
                "inventory", port=server.port, report=probe, output=output
            )

            def fail_link(source: object, destination: object) -> None:
                raise OSError("PRIVATE-PREFLIGHT-MARKER")

            monkeypatch.setattr(publication.os, "link", fail_link)
            code = main(arguments)
            captured = capsys.readouterr()
            assert code == 1
            assert captured.out == ""
            assert captured.err == PREFLIGHT_FAILED
            assert "PRIVATE-PREFLIGHT-MARKER" not in captured.err
            assert server.connections == 0
            assert server.commands == []
            assert not output.exists()
            assert list(artifacts.iterdir()) == []


async def test_keyboard_interrupt_returns_130_and_cleans_staging(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from subaru_mcp.hardware import cli

    async with ScriptedElmServer(obd_script("08100000")) as server:
        with external_tempdir() as directory:
            controls = directory / "controls"
            artifacts = directory / "artifacts"
            controls.mkdir()
            artifacts.mkdir()
            probe = write_probe_report(controls, server.port)
            output = artifacts / "inventory.json"
            arguments = hardware_args(
                "inventory", port=server.port, report=probe, output=output
            )

            def interrupted(coroutine: Any) -> Any:
                coroutine.close()
                raise KeyboardInterrupt

            monkeypatch.setattr(cli.asyncio, "run", interrupted)
            code = cli.main(arguments)
            captured = capsys.readouterr()
            assert code == 130
            assert captured.out == ""
            assert captured.err == "Hardware QA interrupted.\n"
            assert server.connections == 0
            assert not output.exists()
            assert list(artifacts.iterdir()) == []


async def test_private_markers_are_not_echoed_in_report_or_console() -> None:
    marker = "PRIVATE-PROTOCOL-MARKER-4b1d"
    async with ScriptedElmServer(
        obd_script("08100000", adapter=marker, name=marker)
    ) as server:
        with external_tempdir() as directory:
            controls = directory / "controls"
            artifacts = directory / "artifacts"
            controls.mkdir()
            artifacts.mkdir()
            probe = write_probe_report(
                controls,
                server.port,
                adapter=marker,
                name=marker,
            )
            output = artifacts / "inventory.json"
            result = await run_hardware(
                hardware_args(
                    "inventory",
                    port=server.port,
                    report=probe,
                    output=output,
                )
            )
            assert result.returncode == 0, result.stderr
            assert result.stdout == ""
            assert result.stderr == ""
            raw = output.read_bytes()
            assert marker.encode("utf-8") not in raw
            report = read_json(output)
            assert report["status"] == "ok"
            assert marker not in repr(report)
            assert marker not in result.stdout
            assert marker not in result.stderr


async def test_private_marker_in_malformed_reply_never_reaches_console_or_report() -> (
    None
):
    marker = "PRIVATE-REPLY-MARKER-91ac"
    script = obd_script("08100000", scalars={"05": "28"})
    script["0100"] = (marker + "\r>").encode("ascii")
    async with ScriptedElmServer(script) as server:
        with external_tempdir() as directory:
            controls = directory / "controls"
            artifacts = directory / "artifacts"
            controls.mkdir()
            artifacts.mkdir()
            probe = write_probe_report(controls, server.port)
            output = artifacts / "snapshot.json"
            result = await run_hardware(
                hardware_args(
                    "snapshot",
                    port=server.port,
                    report=probe,
                    output=output,
                )
            )
            assert result.returncode == 1
            assert result.stdout == ""
            assert result.stderr == INCOMPLETE
            assert marker not in result.stdout
            assert marker not in result.stderr
            raw = output.read_bytes()
            assert marker.encode("utf-8") not in raw
            report = read_json(output)
            assert report["status"] == "error"
            assert report["error_code"] == "protocol_error"
