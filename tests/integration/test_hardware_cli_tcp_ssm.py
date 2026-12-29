"""CLI-08 and CLI-09: SSM2 identity over loopback TCP."""

import pytest
from hardware_cli_helpers import (
    KLINE_NAME,
    ScriptedElmServer,
    can_ssm_script,
    external_tempdir,
    hardware_args,
    kline_ssm_script,
    read_json,
    run_hardware,
    write_probe_report,
)

pytestmark = pytest.mark.asyncio

KLINE_WARNING = "Warning: K-Line SSM2 configuration is experimental.\n"


@pytest.mark.parametrize("padded", [False, True], ids=["exact", "hw06_padded"])
async def test_ssm_can_success_reports_identity_without_console_leak(
    padded: bool,
) -> None:
    ssm_id = b"\xde\xad\xbe"
    rom_id = b"\xca\xfe\xba\xbe\x01"
    capabilities = b"\x12\x34" + (bytes(94) if padded else b"")
    script = can_ssm_script(ssm_id=ssm_id, rom_id=rom_id, capabilities=capabilities)
    if padded:
        reply = script["AA"]
        assert isinstance(reply, bytes) and reply.startswith(b"069\r")
        assert reply.endswith(b"F: 00\r>")
        script["AA"] = reply.replace(b"F: 00\r>", b"F: 00 00 00 00 00 00 00\r>")
    async with ScriptedElmServer(script) as server:
        with external_tempdir() as directory:
            controls = directory / "controls"
            artifacts = directory / "artifacts"
            controls.mkdir()
            artifacts.mkdir()
            probe = write_probe_report(controls, server.port)
            output = artifacts / "ssm.json"
            result = await run_hardware(
                hardware_args(
                    "ssm-id",
                    port=server.port,
                    report=probe,
                    output=output,
                    confirm_ssm="can",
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
                "ATSP6",
                "ATCAF1",
                "ATH0",
                "ATSH7E0",
                "ATCRA7E8",
                "AA",
            ]
            assert "deadbe" not in result.stdout
            assert "deadbe" not in result.stderr
            assert "cafebabe01" not in result.stdout
            assert "cafebabe01" not in result.stderr
            report = read_json(output)
            assert report["status"] == "ok"
            assert report["operation"] == "ssm-id"
            assert report["obd"] is None
            assert report["protocol"]["confirmed"] is None
            assert report["ssm"]["transport"] == "can"
            assert report["ssm"]["ssm_id"] == "deadbe"
            assert report["ssm"]["rom_id"] == "cafebabe01"
            assert report["ssm"]["capabilities"] == capabilities.hex()
            assert report["ssm"]["capabilities_length"] == len(capabilities)
            assert all(
                command not in {"0100", "0120", "0140", "ATSP0"}
                for command in server.commands
            )
            assert not any(
                command.startswith(("A8", "05A8")) for command in server.commands
            )
            assert list(artifacts.iterdir()) == [output]
            assert server.handler_errors == []


async def test_ssm_kline_success_warns_and_keeps_empty_capabilities() -> None:
    async with ScriptedElmServer(kline_ssm_script(capabilities=b"")) as server:
        with external_tempdir() as directory:
            controls = directory / "controls"
            artifacts = directory / "artifacts"
            controls.mkdir()
            artifacts.mkdir()
            probe = write_probe_report(
                controls,
                server.port,
                name=KLINE_NAME,
                code="4",
                family="K-Line",
            )
            output = artifacts / "ssm.json"
            result = await run_hardware(
                hardware_args(
                    "ssm-id",
                    port=server.port,
                    report=probe,
                    output=output,
                    confirm_ssm="kline",
                )
            )
            assert result.returncode == 0, result.stderr
            assert result.stdout == ""
            assert result.stderr == KLINE_WARNING
            assert server.commands == [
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
            report = read_json(output)
            assert report["status"] == "ok"
            assert report["obd"] is None
            assert report["protocol"]["probe"] == {
                "code": "4",
                "automatic": True,
                "family": "K-Line",
            }
            assert report["ssm"]["transport"] == "kline"
            assert report["ssm"]["capabilities"] == ""
            assert report["ssm"]["capabilities_length"] == 0
            assert report["ssm"]["ssm_id"] == "012345"
            assert "ATSP6" not in server.commands
            assert not any(
                command.startswith(("A8", "05A8")) for command in server.commands
            )
            assert list(artifacts.iterdir()) == [output]
