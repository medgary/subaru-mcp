"""CLI-01 and CLI-02 over a real subprocess and loopback TCP."""

import asyncio
import json

import pytest
from hardware_cli_helpers import (
    DEFAULT_ADAPTER,
    ScriptedElmServer,
    adapter_script,
    external_tempdir,
    hardware_args,
    obd_script,
    probe_report,
    read_json,
    run_hardware,
    run_module,
    write_probe_report,
)

pytestmark = pytest.mark.asyncio

INVALID = "Invalid local configuration.\n"
INCOMPLETE = "Hardware QA did not complete successfully.\n"


async def test_help_exits_zero_without_connecting() -> None:
    async with ScriptedElmServer({}) as server:
        for option in ("--help", "-h"):
            result = await run_hardware([option])
            assert result.returncode == 0
            assert "usage:" in result.stdout
            assert "inventory" in result.stdout
            assert "snapshot" in result.stdout
            assert "ssm-id" in result.stdout
            assert result.stderr == ""
        assert server.connections == 0
        assert server.commands == []


async def test_invalid_configuration_exits_two_and_never_connects() -> None:
    async with ScriptedElmServer({}) as server:
        with external_tempdir() as directory:
            controls = directory / "controls"
            artifacts = directory / "artifacts"
            controls.mkdir()
            artifacts.mkdir()
            report_path = write_probe_report(controls, server.port)
            base_output = artifacts / "result.json"
            base = hardware_args(
                "inventory",
                port=server.port,
                report=report_path,
                output=base_output,
            )
            cases: list[list[str]] = []
            cases.append(
                hardware_args(
                    "inventory",
                    port=server.port,
                    report=report_path,
                    output=artifacts / "missing-confirm.json",
                    confirm_read=False,
                )
            )
            cases.append(
                hardware_args(
                    "inventory",
                    port=server.port,
                    report=report_path,
                    output=artifacts / "host.json",
                    host="localhost",
                )
            )
            repeated = list(base)
            repeated[-1] = str(artifacts / "repeated.json")
            repeated += ["--timeout", "1", "--timeout", "2"]
            cases.append(repeated)
            abbreviation = hardware_args(
                "inventory",
                port=server.port,
                report=report_path,
                output=artifacts / "abbreviated.json",
            )
            abbreviation = [
                "--confirm-rea" if value == "--confirm-read" else value
                for value in abbreviation
            ]
            cases.append(abbreviation)

            wrong_endpoint = controls / "wrong-endpoint.json"
            wrong = probe_report(server.port)
            wrong["port"] = server.port + 1
            wrong_endpoint.write_text(json.dumps(wrong), encoding="utf-8")
            cases.append(
                hardware_args(
                    "inventory",
                    port=server.port,
                    report=wrong_endpoint,
                    output=artifacts / "endpoint.json",
                )
            )

            cases.append(
                hardware_args(
                    "ssm-id",
                    port=server.port,
                    report=report_path,
                    output=artifacts / "ssm-wrong-confirm.json",
                    confirm_ssm="kline",
                )
            )
            code7 = controls / "code7.json"
            code7_report = probe_report(server.port)
            code7_report["ecu_protocol"].update(
                {"name": "CAN", "code": "7", "family": "CAN"}
            )
            code7.write_text(json.dumps(code7_report), encoding="utf-8")
            cases.append(
                hardware_args(
                    "ssm-id",
                    port=server.port,
                    report=code7,
                    output=artifacts / "ssm-code7.json",
                    confirm_ssm="can",
                )
            )

            existing = artifacts / "existing.json"
            existing.write_text("sentinel", encoding="utf-8")
            cases.append(
                hardware_args(
                    "inventory",
                    port=server.port,
                    report=report_path,
                    output=existing,
                )
            )

            for arguments in cases:
                result = await run_hardware(arguments)
                assert result.returncode == 2
                assert result.stdout == ""
                assert result.stderr == INVALID
                assert server.connections == 0
            assert server.commands == []
            assert existing.read_text(encoding="utf-8") == "sentinel"
            assert not base_output.exists()
            assert list(artifacts.iterdir()) == [existing]


async def test_valid_inventory_uses_probe_generated_b_and_exact_commands() -> None:
    async with ScriptedElmServer(
        obd_script("08100000", scalars={"05": "28", "0C": "0000"})
    ) as server:
        with external_tempdir() as directory:
            controls = directory / "controls"
            artifacts = directory / "artifacts"
            controls.mkdir()
            artifacts.mkdir()
            probe_output = controls / "B.json"
            probe_result = await run_module(
                "subaru_mcp.probe",
                [
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(server.port),
                    "--timeout",
                    "1",
                    "--detect-protocol",
                    "--protocol-timeout",
                    "2",
                    "--output",
                    str(probe_output),
                ],
                timeout=10.0,
            )
            assert probe_result.returncode == 0, probe_result.stderr
            probe = read_json(probe_output)
            assert probe["status"] == "ok"
            assert probe["adapter"] == DEFAULT_ADAPTER
            assert probe["ecu_protocol"] == {
                "name": "ISO 15765-4 (CAN 11/500)",
                "code": "6",
                "automatic": True,
                "family": "CAN",
            }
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

            await asyncio.sleep(0.05)
            server.reset_log()
            output = artifacts / "inventory.json"
            result = await run_hardware(
                hardware_args(
                    "inventory",
                    port=server.port,
                    report=probe_output,
                    output=output,
                )
            )
            assert result.returncode == 0, result.stderr
            assert result.stdout == ""
            assert result.stderr == ""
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
            assert server.handler_errors == []
            assert list(artifacts.iterdir()) == [output]
            report = read_json(output)
            assert report["status"] == "ok"
            assert report["operation"] == "inventory"
            assert report["obd"]["advertised_pids"] == ["05", "0C"]
            assert report["protocol"]["probe"] == {
                "code": "6",
                "automatic": True,
                "family": "CAN",
            }
            assert report["protocol"]["confirmed"] == report["protocol"]["probe"]
            assert all(
                candidate["read_status"] == "not_requested"
                for candidate in report["obd"]["candidates"]
            )


async def test_ati_mismatch_exits_one_and_stops_after_ati() -> None:
    async with ScriptedElmServer(adapter_script(adapter="DIFFERENT")) as server:
        with external_tempdir() as directory:
            controls = directory / "controls"
            artifacts = directory / "artifacts"
            controls.mkdir()
            artifacts.mkdir()
            report_path = write_probe_report(controls, server.port)
            output = artifacts / "result.json"
            result = await run_hardware(
                hardware_args(
                    "inventory",
                    port=server.port,
                    report=report_path,
                    output=output,
                )
            )
            assert result.returncode == 1
            assert result.stdout == ""
            assert result.stderr == INCOMPLETE
            assert server.connections == 1
            assert server.commands == ["ATI"]
            report = read_json(output)
            assert report["status"] == "error"
            assert report["error_code"] == "adapter_mismatch"
            assert report["last_phase"] == "ATI"
            assert report["steps"][0]["status"] == "error"
            assert list(artifacts.iterdir()) == [output]
