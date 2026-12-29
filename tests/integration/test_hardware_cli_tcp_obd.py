"""CLI-03 through CLI-07: OBD command sequences and report outcomes on loopback."""

import asyncio

import pytest
from hardware_cli_helpers import (
    ScriptedElmServer,
    external_tempdir,
    hardware_args,
    obd_script,
    prompt_line,
    read_json,
    run_hardware,
    write_probe_report,
)

pytestmark = pytest.mark.asyncio

INCOMPLETE = "Hardware QA did not complete successfully.\n"
KNOWN_PIDS = ["04", "05", "06", "07", "0B", "0C", "0D", "0E", "0F", "10", "11", "33"]


async def test_inventory_loopback_follows_only_first_two_pages() -> None:
    async with ScriptedElmServer(obd_script("00000001", "00000001")) as server:
        with external_tempdir() as directory:
            controls = directory / "controls"
            artifacts = directory / "artifacts"
            controls.mkdir()
            artifacts.mkdir()
            probe = write_probe_report(controls, server.port)
            output = artifacts / "inventory.json"
            result = await run_hardware(
                hardware_args(
                    "inventory", port=server.port, report=probe, output=output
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
                "0120",
                "ATDP",
                "ATDPN",
            ]
            assert "0140" not in server.commands
            report = read_json(output)
            assert report["status"] == "ok"
            assert report["obd"]["continuation"] == {
                "first_to_second": True,
                "second_to_third": True,
                "third_page_requested": False,
            }
            assert all(
                candidate["read_status"] == "not_requested"
                for candidate in report["obd"]["candidates"]
            )
            assert list(artifacts.iterdir()) == [output]
            assert server.handler_errors == []


async def test_first_bitmap_no_data_is_partial_and_stops_over_loopback() -> None:
    async with ScriptedElmServer(obd_script(None)) as server:
        with external_tempdir() as directory:
            controls = directory / "controls"
            artifacts = directory / "artifacts"
            controls.mkdir()
            artifacts.mkdir()
            probe = write_probe_report(controls, server.port)
            output = artifacts / "inventory.json"
            result = await run_hardware(
                hardware_args(
                    "inventory", port=server.port, report=probe, output=output
                )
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
            ]
            report = read_json(output)
            assert report["status"] == "partial"
            assert report["error_code"] == "first_bitmap_unavailable"
            assert report["protocol"]["confirmed"] is None
            assert report["obd"]["pages"][1]["status"] == "skipped"


async def test_snapshot_all_twelve_decoders_over_loopback() -> None:
    payloads = {
        "05": "5A",
        "0C": "0FA0",
        "0D": "50",
        "0E": "9C",
        "0F": "23",
        "10": "01F4",
        "11": "FF",
        "33": "65",
        "04": "66",
        "06": "B4",
        "07": "40",
        "0B": "64",
    }
    async with ScriptedElmServer(
        obd_script("1E3F8001", "00002000", scalars=payloads)
    ) as server:
        with external_tempdir() as directory:
            controls = directory / "controls"
            artifacts = directory / "artifacts"
            controls.mkdir()
            artifacts.mkdir()
            probe = write_probe_report(controls, server.port)
            output = artifacts / "snapshot.json"
            result = await run_hardware(
                hardware_args(
                    "snapshot", port=server.port, report=probe, output=output
                ),
                timeout=20.0,
            )
            assert result.returncode == 0, result.stderr
            assert result.stdout == ""
            assert result.stderr == ""
            assert server.commands == [
                "ATI",
                "ATE0",
                "ATL0",
                "ATS0",
                "ATSP0",
                "0100",
                "0120",
                "ATDP",
                "ATDPN",
                "0104",
                "0105",
                "0106",
                "0107",
                "010B",
                "010C",
                "010D",
                "010E",
                "010F",
                "0110",
                "0111",
                "0133",
            ]
            assert len(server.commands) == len(set(server.commands))
            report = read_json(output)
            assert report["status"] == "ok"
            candidates = {
                candidate["pid"]: candidate for candidate in report["obd"]["candidates"]
            }
            assert list(candidates) == KNOWN_PIDS
            assert all(
                candidate["read_status"] == "ok" for candidate in candidates.values()
            )
            assert candidates["05"]["value"] == 50.0
            assert candidates["0C"]["value"] == pytest.approx(1000.0)
            assert candidates["0E"]["value"] == 14.0
            assert candidates["33"]["value"] == 101.0
            assert list(artifacts.iterdir()) == [output]


async def test_snapshot_no_data_midway_exits_one_and_keeps_prior_value() -> None:
    script = obd_script("08180000", scalars={"05": "28", "0D": "50"})
    script["010C"] = prompt_line("NO DATA")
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
            report = read_json(output)
            assert report["status"] == "partial"
            assert report["error_code"] == "obd_pid_no_data"
            candidates = {
                candidate["pid"]: candidate for candidate in report["obd"]["candidates"]
            }
            assert candidates["05"]["read_status"] == "ok"
            assert candidates["05"]["value"] == 0.0
            assert candidates["0C"]["read_status"] == "no_data"
            assert candidates["0C"]["value"] is None
            assert candidates["0D"]["read_status"] == "not_attempted"
            assert "010D" not in server.commands


async def test_empty_snapshot_exits_one_while_inventory_exits_zero() -> None:
    async with ScriptedElmServer(obd_script("00000000")) as server:
        with external_tempdir() as directory:
            controls = directory / "controls"
            artifacts = directory / "artifacts"
            controls.mkdir()
            artifacts.mkdir()
            probe = write_probe_report(controls, server.port)
            inventory_output = artifacts / "inventory.json"
            inventory = await run_hardware(
                hardware_args(
                    "inventory",
                    port=server.port,
                    report=probe,
                    output=inventory_output,
                )
            )
            assert inventory.returncode == 0, inventory.stderr
            assert read_json(inventory_output)["status"] == "ok"

            await asyncio.sleep(0.05)
            server.reset_log()
            snapshot_output = artifacts / "snapshot.json"
            snapshot = await run_hardware(
                hardware_args(
                    "snapshot",
                    port=server.port,
                    report=probe,
                    output=snapshot_output,
                )
            )
            assert snapshot.returncode == 1
            assert snapshot.stdout == ""
            assert snapshot.stderr == INCOMPLETE
            assert server.commands[-2:] == ["ATDP", "ATDPN"]
            assert not any(
                command in {"0104", "0105", "010C", "0133"}
                for command in server.commands
            )
            report = read_json(snapshot_output)
            assert report["status"] == "error"
            assert report["error_code"] == "empty_snapshot"
            assert all(
                candidate["read_status"] == "skipped"
                for candidate in report["obd"]["candidates"]
            )


async def test_protocol_mismatch_exits_one_and_never_reads_scalars() -> None:
    script = obd_script("08100000", scalars={"05": "28", "0C": "0000"})
    script["ATDP"] = prompt_line("ISO 9141-2")
    script["ATDPN"] = prompt_line("A3")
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
            ]
            report = read_json(output)
            assert report["status"] == "error"
            assert report["error_code"] == "protocol_mismatch"
            assert report["protocol"]["confirmed"]["code"] == "3"


async def test_two_responses_to_first_bitmap_exit_one_without_scalars() -> None:
    script = obd_script("08100000", scalars={"05": "28"})
    script["0100"] = b"4100 08100000\r4100 08100000\r>"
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
            ]
            report = read_json(output)
            assert report["status"] == "error"
            assert report["error_code"] == "protocol_error"
            assert report["obd"]["advertised_pids"] == []
            assert all(page["status"] == "unknown" for page in report["obd"]["pages"])
            assert "0105" not in server.commands
