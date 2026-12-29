"""Q2-01–Q2-03 and Q2-09–Q2-12 over real CLI loopback TCP."""

from __future__ import annotations

import json

import pytest
from hardware_cli_helpers import (
    ScriptedElmServer,
    external_tempdir,
    run_module,
    write_probe_report,
)
from hardware_qa02_helpers import (
    EXPECTED_FIELDS,
    EXPECTED_PROFILES,
    READ_VALUES,
    ROM_ID,
    SSM_ID,
    expected_commands,
    identity_report,
    qa02_args,
    read_json,
    run_qa02,
    sha256_file,
    ssm_script,
    write_identity,
)

from subaru_mcp.hardware_qa02.profiles import Operation
from subaru_mcp.ssm.codec import EcuIdentity

pytestmark = pytest.mark.asyncio

INVALID = "Invalid local configuration.\n"
INCOMPLETE = "Hardware QA did not complete successfully.\n"
EXPECTED_VALUES = {
    "p70": 0.0,
    "p63": 1.0,
    "p64": 127.0,
    "p69": 128.0,
    "p1": 12800 / 255,
    "p2": 88.0,
    "p3": 0.0,
    "p4": 99.21875,
}


async def test_help_is_single_switch_and_never_connects() -> None:
    async with ScriptedElmServer({}) as server:
        for option in ("--help", "-h"):
            result = await run_qa02([option])
            assert result.returncode == 0
            assert result.stderr == ""
            assert "hardware_qa02" in result.stdout
            assert "roughness-4" in result.stdout
            assert "HW-11" in result.stdout
            assert "--identity-sha256" in result.stdout
        assert server.connections == 0
        assert server.commands == []
        combined = await run_qa02(["--help", "roughness-4"])
        assert combined.returncode == 2
        assert combined.stderr == INVALID
        assert combined.stdout == ""


async def test_invalid_configuration_never_opens_tcp() -> None:
    async with ScriptedElmServer({}) as server:
        with external_tempdir() as directory:
            controls = directory / "controls"
            artifacts = directory / "artifacts"
            controls.mkdir()
            artifacts.mkdir()
            report = write_probe_report(controls, server.port)
            identity = write_identity(controls)
            digest = sha256_file(identity)
            base = qa02_args(
                Operation.ROUGHNESS_4,
                port=server.port,
                probe_report=report,
                identity_report=identity,
                identity_sha256=digest,
                output=artifacts / "base.json",
            )
            cases: list[list[str]] = []
            missing = list(base)
            missing.remove("--confirm-read")
            cases.append(missing)
            wrong_stage = list(base)
            wrong_stage[wrong_stage.index("--confirm-stage") + 1] = "HW-08"
            cases.append(wrong_stage)
            wrong_hash = list(base)
            wrong_hash[wrong_hash.index("--identity-sha256") + 1] = "0" * 64
            cases.append(wrong_hash)
            idle_extra = list(base) + ["--confirm-idle"]
            cases.append(idle_extra)
            wrong_branch = list(base)
            wrong_branch[wrong_branch.index("--confirm-ssm") + 1] = "kline"
            cases.append(wrong_branch)
            for index, case in enumerate(cases):
                case[case.index("--output") + 1] = str(artifacts / f"bad-{index}.json")
                result = await run_qa02(case)
                assert result.returncode == 2
                assert result.stderr == INVALID
                assert result.stdout == ""
            bad_probe = read_json(report)
            bad_probe["ecu_protocol"]["code"] = "A6"
            bad_probe_path = controls / "bad-B.json"
            bad_probe_path.write_text(json.dumps(bad_probe), encoding="utf-8")
            bad_b = list(base)
            bad_b[bad_b.index("--probe-report") + 1] = str(bad_probe_path)
            bad_b[bad_b.index("--output") + 1] = str(artifacts / "bad-B.json")
            result = await run_qa02(bad_b)
            assert result.returncode == 2
            assert result.stderr == INVALID
            assert result.stdout == ""
            assert server.connections == 0
            assert server.commands == []
            assert list(artifacts.iterdir()) == []


async def test_reference_from_real_qa01_loopback_is_accepted() -> None:
    async with ScriptedElmServer(ssm_script(reads={0xD9: 0x00})) as server:
        with external_tempdir() as directory:
            controls = directory / "controls"
            artifacts = directory / "artifacts"
            controls.mkdir()
            artifacts.mkdir()
            probe = write_probe_report(controls, server.port)
            qa01_output = artifacts / "qa01-ssm-id.json"
            qa01 = await run_module(
                "subaru_mcp.hardware",
                [
                    "ssm-id",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(server.port),
                    "--probe-report",
                    str(probe),
                    "--output",
                    str(qa01_output),
                    "--confirm-read",
                    "--confirm-ssm",
                    "can",
                    "--timeout",
                    "5",
                ],
                timeout=15.0,
            )
            assert qa01.returncode == 0, qa01.stderr
            reference = read_json(qa01_output)
            assert reference["status"] == "ok"
            assert reference["ssm"]["capabilities_length"] == 96
            assert reference["protocol"]["confirmed"] is None
            server.reset_log()

            output = artifacts / "qa-02.json"
            result = await run_qa02(
                qa02_args(
                    Operation.ROUGHNESS_4,
                    port=server.port,
                    probe_report=probe,
                    identity_report=qa01_output,
                    identity_sha256=sha256_file(qa01_output),
                    output=output,
                )
            )
            assert result.returncode == 0, result.stderr
            assert result.stdout == ""
            assert result.stderr == ""
            report = read_json(output)
            assert report["status"] == "ok"
            assert report["stage"] == "HW-07"
            assert report["checks"] == {
                "adapter_match": True,
                "ssm_id_match": True,
                "rom_id_match": True,
                "capabilities_match": True,
                "plan_authorized": True,
            }
            assert server.commands == expected_commands(Operation.ROUGHNESS_4)
            assert [item for item in server.commands if item.startswith("A8")] == [
                "A8000000D9"
            ]


@pytest.mark.parametrize("operation", list(Operation))
async def test_all_five_profiles_through_real_cli_and_loopback(
    operation: Operation,
) -> None:
    profile = EXPECTED_PROFILES[operation.value]
    async with ScriptedElmServer(ssm_script()) as server:
        with external_tempdir() as directory:
            controls = directory / "controls"
            artifacts = directory / "artifacts"
            controls.mkdir()
            artifacts.mkdir()
            probe = write_probe_report(controls, server.port)
            identity = write_identity(controls)
            output = artifacts / f"{operation.value}.json"
            result = await run_qa02(
                qa02_args(
                    operation,
                    port=server.port,
                    probe_report=probe,
                    identity_report=identity,
                    identity_sha256=sha256_file(identity),
                    output=output,
                ),
                timeout=35.0,
            )
            assert result.returncode == 0, result.stderr
            assert result.stdout == ""
            assert result.stderr == ""
            report = read_json(output)
            assert report["status"] == "ok"
            assert report["last_phase"] == "complete"
            assert report["error_code"] is None
            assert report["cleanup_error"] is None
            assert report["stage"] == profile.stage
            assert report["operation"] == operation.value
            assert report["engine_state"] == profile.engine_state
            assert report["plan"] == {
                "ids": list(profile.ids),
                "cycles": profile.cycles,
                "interval_ms": profile.interval_ms,
                "planned_count": profile.planned_count,
                "deadline_s": 60,
                "timeout_s": 5.0,
            }
            assert server.commands == expected_commands(operation)
            assert server.commands.count("AA") == 1
            samples = report["samples"]
            assert len(samples) == profile.planned_count
            for index, sample in enumerate(samples):
                identifier = profile.ids[index % len(profile.ids)]
                assert sample["id"] == identifier
                assert sample["seq"] == index + 1
                assert sample["cycle"] == 1 + index // len(profile.ids)
                assert sample["status"] == "ok"
                address, unit = EXPECTED_FIELDS[identifier]
                assert sample["raw_u8"] == READ_VALUES[address]
                assert sample["unit"] == unit
                assert sample["value"] == EXPECTED_VALUES[identifier]
                if index:
                    previous = samples[index - 1]
                    assert (
                        sample["start_offset_ms"] - previous["start_offset_ms"]
                        >= profile.interval_ms - 0.001
                    )
            assert list(artifacts.iterdir()) == [output]
            assert sorted(item.name for item in controls.iterdir()) == [
                "probe.json",
                "ssm-id.json",
            ]


async def test_partial_report_is_published_and_exits_one() -> None:
    async with ScriptedElmServer(ssm_script()) as server:
        server.script["A8000000CE"] = b"NO DATA\r>"
        with external_tempdir() as directory:
            controls = directory / "controls"
            artifacts = directory / "artifacts"
            controls.mkdir()
            artifacts.mkdir()
            probe = write_probe_report(controls, server.port)
            identity = write_identity(controls)
            output = artifacts / "partial.json"
            result = await run_qa02(
                qa02_args(
                    Operation.ROUGHNESS_ALL,
                    port=server.port,
                    probe_report=probe,
                    identity_report=identity,
                    identity_sha256=sha256_file(identity),
                    output=output,
                )
            )
            assert result.returncode == 1
            assert result.stdout == ""
            assert result.stderr == INCOMPLETE
            report = read_json(output)
            assert report["status"] == "partial"
            assert report["error_code"] == "no_data"
            assert [item["status"] for item in report["samples"]] == [
                "ok",
                "error",
                "not_attempted",
                "not_attempted",
            ]
            assert [item for item in server.commands if item.startswith("A8")] == [
                "A8000000D9",
                "A8000000CE",
            ]
            assert list(artifacts.iterdir()) == [output]


async def test_identity_mismatch_publishes_error_and_sends_no_a8() -> None:
    actual = EcuIdentity(
        SSM_ID,
        ROM_ID,
        b"\x00" * 95,
    )
    async with ScriptedElmServer(ssm_script(identity=actual)) as server:
        with external_tempdir() as directory:
            controls = directory / "controls"
            artifacts = directory / "artifacts"
            controls.mkdir()
            artifacts.mkdir()
            probe = write_probe_report(controls, server.port)
            identity = write_identity(controls)
            output = artifacts / "mismatch.json"
            result = await run_qa02(
                qa02_args(
                    Operation.ROUGHNESS_4,
                    port=server.port,
                    probe_report=probe,
                    identity_report=identity,
                    identity_sha256=sha256_file(identity),
                    output=output,
                )
            )
            assert result.returncode == 1
            assert result.stderr == INCOMPLETE
            report = read_json(output)
            assert report["status"] == "error"
            assert report["last_phase"] == "identity_check"
            assert report["error_code"] == "capabilities_mismatch"
            assert report["checks"]["ssm_id_match"] is True
            assert report["checks"]["rom_id_match"] is True
            assert report["checks"]["capabilities_match"] is False
            assert not any(command.startswith("A8") for command in server.commands)
            assert report["summary"]["attempted"] == 0
            assert list(artifacts.iterdir()) == [output]


async def test_identity_report_fixture_is_strict_json() -> None:
    report = identity_report()
    text = json.dumps(report)
    assert json.loads(text) == report
    assert report["ssm"]["ssm_id"] == SSM_ID.hex()
    assert report["ssm"]["rom_id"] == ROM_ID.hex()
    assert report["ssm"]["capabilities_length"] == 96
    assert len(report["ssm"]["capabilities"]) == 192
