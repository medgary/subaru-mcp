"""Second submission: F4-F6 boundaries and D1-P protocol identification."""

import os
import stat
from pathlib import Path
from typing import Any

import pytest
from hardware_cli_helpers import (
    STALL,
    ScriptedElmServer,
    external_tempdir,
    hardware_args,
    obd_script,
    prompt_line,
    read_json,
    run_hardware,
    run_python_code,
    write_probe_report,
)

from subaru_mcp.hardware.cli import main
from subaru_mcp.hardware.publication import PreparedPublication

pytestmark = pytest.mark.asyncio

INVALID = "Invalid local configuration.\n"
INCOMPLETE = "Hardware QA did not complete successfully.\n"
PUBLICATION_FAILED = (
    "Hardware QA report publication failed; the operation may have run.\n"
)
PREFLIGHT_FAILED = (
    "Hardware QA report publication is unavailable; no adapter connection was opened.\n"
)
INTERRUPTED = "Hardware QA interrupted.\n"
CLEANUP_FAILED = "Hardware QA temporary report cleanup failed.\n"

_HOOKED_MAIN = """\
import os
import sys
from pathlib import Path

import subaru_mcp.hardware.cli as cli
import subaru_mcp.hardware.config as config
import subaru_mcp.hardware.publication as publication

mode = sys.argv[1]
args = sys.argv[2:]

if mode == "interrupt_parse":
    def interrupt(*unused_args, **unused_kwargs):
        raise KeyboardInterrupt("PRIVATE-PARSE")
    cli.parse_arguments = interrupt
elif mode == "interrupt_read_b":
    def interrupt(*unused_args, **unused_kwargs):
        raise KeyboardInterrupt("PRIVATE-READ-B")
    config._read_bounded = interrupt
elif mode == "interrupt_preflight":
    def interrupt(*unused_args, **unused_kwargs):
        raise KeyboardInterrupt("PRIVATE-PREFLIGHT")
    cli.PreparedPublication.prepare = interrupt
elif mode == "interrupt_execution":
    marker = Path(os.environ["HQ01_CLOSE_MARKER"])

    class FakeTransport:
        def __init__(self, *unused_args, **unused_kwargs):
            self.connected = False
            self.connection_generation = 0

        async def connect(self):
            self.connected = True
            raise KeyboardInterrupt("PRIVATE-EXECUTION")

        async def write(self, data):
            raise AssertionError("unexpected write")

        async def read(self, max_bytes=4096):
            raise AssertionError("unexpected read")

        async def close(self):
            self.connected = False
            marker.write_text("closed", encoding="utf-8")

    cli.TcpTransport = FakeTransport
elif mode == "interrupt_cleanup":
    def interrupt(*unused_args, **unused_kwargs):
        raise KeyboardInterrupt("PRIVATE-CLEANUP")
    publication.shutil.rmtree = interrupt
elif mode == "fail_cleanup":
    def fail(*unused_args, **unused_kwargs):
        raise OSError("PRIVATE-CLEANUP")
    publication.shutil.rmtree = fail
elif mode == "fail_preflight_cleanup":
    def fail_link(*unused_args, **unused_kwargs):
        raise OSError("PRIVATE-LINK")

    def fail_cleanup(*unused_args, **unused_kwargs):
        raise OSError("PRIVATE-CLEANUP")

    publication.os.link = fail_link
    publication.shutil.rmtree = fail_cleanup
elif mode == "interrupt_preflight_cleanup":
    def fail_link(*unused_args, **unused_kwargs):
        raise OSError("PRIVATE-LINK")

    def interrupt_cleanup(*unused_args, **unused_kwargs):
        raise KeyboardInterrupt("PRIVATE-CLEANUP")

    publication.os.link = fail_link
    publication.shutil.rmtree = interrupt_cleanup
elif mode == "short_overall":
    real_run_operation = cli.run_operation

    def run_with_short_budget(config, transport, *, overall_timeout=60.0):
        return real_run_operation(config, transport, overall_timeout=0.3)

    cli.run_operation = run_with_short_budget
elif mode == "hanging_close":
    import asyncio

    real_transport = cli.TcpTransport
    marker = Path(os.environ["HQ01_CLOSE_MARKER"])

    class HangingCloseTransport(real_transport):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.release = asyncio.Event()

        async def close(self):
            if not self.connected:
                await super().close()
                return
            try:
                await self.release.wait()
            finally:
                await super().close()
                marker.write_text("closed", encoding="utf-8")

    cli.TcpTransport = HangingCloseTransport
    real_run_operation = cli.run_operation

    def run_with_short_budget(config, transport, *, overall_timeout=60.0):
        return real_run_operation(config, transport, overall_timeout=0.5)

    cli.run_operation = run_with_short_budget
else:
    raise SystemExit(2)

raise SystemExit(cli.main(args))
"""


def _fake_symlink_stat() -> os.stat_result:
    return os.stat_result(
        (
            stat.S_IFLNK | 0o777,
            0,
            0,
            1,
            0,
            0,
            0,
            0,
            0,
            0,
        )
    )


def _below(path: Path, redirect: Path) -> bool:
    return redirect in path.parents


def _guard_redirected_tree(
    monkeypatch: pytest.MonkeyPatch, redirect: Path
) -> list[Path]:
    calls: list[Path] = []
    real_lstat = os.lstat
    real_exists = Path.exists
    real_resolve = Path.resolve
    real_lexists = os.path.lexists

    def guarded_lstat(
        path: os.PathLike[str] | str, *args: Any, **kwargs: Any
    ) -> os.stat_result:
        candidate = Path(path)
        calls.append(candidate)
        if candidate == redirect:
            return _fake_symlink_stat()
        if _below(candidate, redirect):
            raise AssertionError(f"descendant lstat accessed: {candidate}")
        return real_lstat(path, *args, **kwargs)

    def guarded_exists(path: Path, *args: Any, **kwargs: Any) -> bool:
        if _below(path, redirect):
            raise AssertionError(f"descendant exists accessed: {path}")
        return real_exists(path, *args, **kwargs)

    def guarded_resolve(path: Path, *args: Any, **kwargs: Any) -> Path:
        if _below(path, redirect):
            raise AssertionError(f"descendant resolve accessed: {path}")
        return real_resolve(path, *args, **kwargs)

    def guarded_lexists(path: os.PathLike[str] | str) -> bool:
        candidate = Path(path)
        if _below(candidate, redirect):
            raise AssertionError(f"descendant lexists accessed: {candidate}")
        return real_lexists(path)

    def guarded_read(path: Path) -> bytes:
        raise AssertionError(f"probe report opened: {path}")

    monkeypatch.setattr(os, "lstat", guarded_lstat)
    monkeypatch.setattr(Path, "exists", guarded_exists)
    monkeypatch.setattr(Path, "resolve", guarded_resolve)
    monkeypatch.setattr(os.path, "lexists", guarded_lexists)
    monkeypatch.setattr("subaru_mcp.hardware.config._read_bounded", guarded_read)
    return calls


async def test_redirected_paths_exit_two_before_prepare_or_network(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async with ScriptedElmServer({}) as server:
        with external_tempdir() as directory:
            controls = directory / "controls"
            artifacts = directory / "artifacts"
            controls.mkdir()
            artifacts.mkdir()
            redirect = directory / "redirect"
            real_probe = write_probe_report(controls, server.port)
            prepare_calls: list[Path] = []

            def forbidden_prepare(output: Path) -> None:
                prepare_calls.append(output)
                raise AssertionError("prepare must not run")

            monkeypatch.setattr(PreparedPublication, "prepare", forbidden_prepare)

            fake_probe = redirect / "child" / "probe.json"
            probe_output = artifacts / "probe-path.json"
            with monkeypatch.context() as context:
                calls = _guard_redirected_tree(context, redirect)
                code = main(
                    hardware_args(
                        "inventory",
                        port=server.port,
                        report=fake_probe,
                        output=probe_output,
                    )
                )
                captured = capsys.readouterr()
            assert code == 2
            assert captured.out == ""
            assert captured.err == INVALID
            assert calls[-1] == redirect
            assert all(not _below(path, redirect) for path in calls)
            assert not probe_output.exists()

            fake_output = redirect / "child" / "result.json"
            with monkeypatch.context() as context:
                calls = _guard_redirected_tree(context, redirect)
                code = main(
                    hardware_args(
                        "inventory",
                        port=server.port,
                        report=real_probe,
                        output=fake_output,
                    )
                )
                captured = capsys.readouterr()
            assert code == 2
            assert captured.out == ""
            assert captured.err == INVALID
            assert calls[-1] == redirect
            assert all(not _below(path, redirect) for path in calls)
            assert not fake_output.exists()
            assert prepare_calls == []
            assert list(artifacts.iterdir()) == []
            assert server.connections == 0
            assert server.commands == []


@pytest.mark.parametrize(
    "operation,confirm_ssm",
    [("inventory", None), ("snapshot", None), ("ssm-id", "can")],
)
async def test_known_protocol_name_contradiction_exits_two_before_prepare_or_network(
    operation: str,
    confirm_ssm: str | None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    async with ScriptedElmServer({}) as server:
        with external_tempdir() as directory:
            controls = directory / "controls"
            artifacts = directory / "artifacts"
            controls.mkdir()
            artifacts.mkdir()
            probe = write_probe_report(
                controls,
                server.port,
                filename="contradictory.json",
                name="ISO 9141-2",
                code="6",
                family="CAN",
            )
            output = artifacts / f"{operation}.json"
            prepare_calls: list[Path] = []

            def forbidden_prepare(report_output: Path) -> None:
                prepare_calls.append(report_output)
                raise AssertionError("prepare must not run")

            monkeypatch.setattr(PreparedPublication, "prepare", forbidden_prepare)
            code = main(
                hardware_args(
                    operation,
                    port=server.port,
                    report=probe,
                    output=output,
                    confirm_ssm=confirm_ssm,
                )
            )
            captured = capsys.readouterr()
            assert code == 2
            assert captured.out == ""
            assert captured.err == INVALID
            assert prepare_calls == []
            assert not output.exists()
            assert list(artifacts.iterdir()) == []
            assert server.connections == 0
            assert server.commands == []


@pytest.mark.parametrize(
    "operation,confirm_ssm",
    [("inventory", None), ("snapshot", None), ("ssm-id", "can")],
)
async def test_prefixed_atdpn_code_exits_two_before_prepare_or_network(
    operation: str,
    confirm_ssm: str | None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    async with ScriptedElmServer({}) as server:
        with external_tempdir() as directory:
            controls = directory / "controls"
            artifacts = directory / "artifacts"
            controls.mkdir()
            artifacts.mkdir()
            probe = write_probe_report(
                controls,
                server.port,
                filename="prefixed.json",
                name="ISO 15765-4 (CAN 11/500)",
                code="A6",
                family="CAN",
            )
            output = artifacts / f"{operation}.json"
            prepare_calls: list[Path] = []

            def forbidden_prepare(report_output: Path) -> None:
                prepare_calls.append(report_output)
                raise AssertionError("prepare must not run")

            monkeypatch.setattr(PreparedPublication, "prepare", forbidden_prepare)
            code = main(
                hardware_args(
                    operation,
                    port=server.port,
                    report=probe,
                    output=output,
                    confirm_ssm=confirm_ssm,
                )
            )
            captured = capsys.readouterr()
            assert code == 2
            assert captured.out == ""
            assert captured.err == INVALID
            assert prepare_calls == []
            assert not output.exists()
            assert list(artifacts.iterdir()) == []
            assert server.connections == 0
            assert server.commands == []


async def test_runtime_protocol_name_contradiction_stops_before_scalars() -> None:
    script = obd_script("08100000", scalars={"05": "28", "0C": "0000"})
    script["ATDP"] = prompt_line("ISO 9141-2")
    script["ATDPN"] = prompt_line("A6")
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
            assert report["protocol"]["confirmed"] == {
                "code": "6",
                "automatic": True,
                "family": "CAN",
            }
            assert "0105" not in server.commands
            assert "010C" not in server.commands


async def test_cleanup_failure_after_publish_is_signaled_and_keeps_final_json() -> None:
    async with ScriptedElmServer(obd_script("08100000")) as server:
        with external_tempdir() as directory:
            controls = directory / "controls"
            artifacts = directory / "artifacts"
            controls.mkdir()
            artifacts.mkdir()
            probe = write_probe_report(controls, server.port)
            output = artifacts / "inventory.json"
            result = await run_python_code(
                _HOOKED_MAIN,
                [
                    "fail_cleanup",
                    *hardware_args(
                        "inventory",
                        port=server.port,
                        report=probe,
                        output=output,
                    ),
                ],
                timeout=15.0,
            )
            assert result.returncode == 1
            assert result.stdout == ""
            assert result.stderr == CLEANUP_FAILED
            assert read_json(output)["status"] == "ok"
            assert any(
                item.name.startswith(".hardware-qa-") for item in artifacts.iterdir()
            )


async def test_publication_failure_message_survives_cleanup_failure() -> None:
    with external_tempdir() as directory:
        controls = directory / "controls"
        artifacts = directory / "artifacts"
        controls.mkdir()
        artifacts.mkdir()
        output = artifacts / "raced.json"
        sentinel = b"foreign-file-control"

        def race(command: str) -> None:
            if command == "ATI" and not output.exists():
                output.write_bytes(sentinel)

        async with ScriptedElmServer(obd_script("08100000"), on_command=race) as server:
            probe = write_probe_report(controls, server.port)
            result = await run_python_code(
                _HOOKED_MAIN,
                [
                    "fail_cleanup",
                    *hardware_args(
                        "inventory",
                        port=server.port,
                        report=probe,
                        output=output,
                    ),
                ],
                timeout=15.0,
            )
            assert result.returncode == 1
            assert result.stdout == ""
            assert result.stderr == PUBLICATION_FAILED + CLEANUP_FAILED
            assert output.read_bytes() == sentinel
            assert any(
                item.name.startswith(".hardware-qa-") for item in artifacts.iterdir()
            )


async def test_preflight_cleanup_failure_preserves_preflight_message() -> None:
    async with ScriptedElmServer({}) as server:
        with external_tempdir() as directory:
            controls = directory / "controls"
            artifacts = directory / "artifacts"
            controls.mkdir()
            artifacts.mkdir()
            probe = write_probe_report(controls, server.port)
            output = artifacts / "inventory.json"
            result = await run_python_code(
                _HOOKED_MAIN,
                [
                    "fail_preflight_cleanup",
                    *hardware_args(
                        "inventory",
                        port=server.port,
                        report=probe,
                        output=output,
                    ),
                ],
                timeout=15.0,
            )
            assert result.returncode == 1
            assert result.stdout == ""
            assert result.stderr == PREFLIGHT_FAILED + CLEANUP_FAILED
            assert not output.exists()
            assert any(
                item.name.startswith(".hardware-qa-") for item in artifacts.iterdir()
            )
            assert server.connections == 0


async def test_keyboard_interrupt_during_preflight_cleanup_reports_residue() -> None:
    async with ScriptedElmServer({}) as server:
        with external_tempdir() as directory:
            controls = directory / "controls"
            artifacts = directory / "artifacts"
            controls.mkdir()
            artifacts.mkdir()
            probe = write_probe_report(controls, server.port)
            output = artifacts / "inventory.json"
            result = await run_python_code(
                _HOOKED_MAIN,
                [
                    "interrupt_preflight_cleanup",
                    *hardware_args(
                        "inventory",
                        port=server.port,
                        report=probe,
                        output=output,
                    ),
                ],
                timeout=15.0,
            )
            assert result.returncode == 130
            assert result.stdout == ""
            assert result.stderr == INTERRUPTED + CLEANUP_FAILED
            assert not output.exists()
            assert any(
                item.name.startswith(".hardware-qa-") for item in artifacts.iterdir()
            )
            assert server.connections == 0
            assert server.commands == []


async def test_keyboard_interrupt_during_argument_parsing_exits_130() -> None:
    result = await run_python_code(
        _HOOKED_MAIN,
        ["interrupt_parse", "inventory"],
        timeout=15.0,
    )
    assert result.returncode == 130
    assert result.stdout == ""
    assert result.stderr == INTERRUPTED


async def test_keyboard_interrupt_while_reading_b_exits_130_without_network() -> None:
    async with ScriptedElmServer({}) as server:
        with external_tempdir() as directory:
            controls = directory / "controls"
            artifacts = directory / "artifacts"
            controls.mkdir()
            artifacts.mkdir()
            probe = write_probe_report(controls, server.port)
            output = artifacts / "inventory.json"
            result = await run_python_code(
                _HOOKED_MAIN,
                [
                    "interrupt_read_b",
                    *hardware_args(
                        "inventory",
                        port=server.port,
                        report=probe,
                        output=output,
                    ),
                ],
                timeout=15.0,
            )
            assert result.returncode == 130
            assert result.stdout == ""
            assert result.stderr == INTERRUPTED
            assert server.connections == 0
            assert not output.exists()
            assert list(artifacts.iterdir()) == []


async def test_keyboard_interrupt_during_preflight_exits_130_without_network() -> None:
    async with ScriptedElmServer({}) as server:
        with external_tempdir() as directory:
            controls = directory / "controls"
            artifacts = directory / "artifacts"
            controls.mkdir()
            artifacts.mkdir()
            probe = write_probe_report(controls, server.port)
            output = artifacts / "inventory.json"
            result = await run_python_code(
                _HOOKED_MAIN,
                [
                    "interrupt_preflight",
                    *hardware_args(
                        "inventory",
                        port=server.port,
                        report=probe,
                        output=output,
                    ),
                ],
                timeout=15.0,
            )
            assert result.returncode == 130
            assert result.stdout == ""
            assert result.stderr == INTERRUPTED
            assert server.connections == 0
            assert not output.exists()
            assert list(artifacts.iterdir()) == []


async def test_keyboard_interrupt_during_execution_closes_and_cleans() -> None:
    with external_tempdir() as directory:
        controls = directory / "controls"
        artifacts = directory / "artifacts"
        controls.mkdir()
        artifacts.mkdir()
        probe = write_probe_report(controls, 35000)
        output = artifacts / "inventory.json"
        marker = controls / "closed.txt"
        result = await run_python_code(
            _HOOKED_MAIN,
            [
                "interrupt_execution",
                *hardware_args(
                    "inventory",
                    port=35000,
                    report=probe,
                    output=output,
                ),
            ],
            timeout=15.0,
            environment_extra={"HQ01_CLOSE_MARKER": str(marker)},
        )
        assert result.returncode == 130
        assert result.stdout == ""
        assert result.stderr == INTERRUPTED
        assert marker.read_text(encoding="utf-8") == "closed"
        assert not output.exists()
        assert list(artifacts.iterdir()) == []


async def test_keyboard_interrupt_during_cleanup_keeps_published_json_and_signals() -> (
    None
):
    async with ScriptedElmServer(obd_script("08100000")) as server:
        with external_tempdir() as directory:
            controls = directory / "controls"
            artifacts = directory / "artifacts"
            controls.mkdir()
            artifacts.mkdir()
            probe = write_probe_report(controls, server.port)
            output = artifacts / "inventory.json"
            result = await run_python_code(
                _HOOKED_MAIN,
                [
                    "interrupt_cleanup",
                    *hardware_args(
                        "inventory",
                        port=server.port,
                        report=probe,
                        output=output,
                    ),
                ],
                timeout=15.0,
            )
            assert result.returncode == 130
            assert result.stdout == ""
            assert result.stderr == INTERRUPTED + CLEANUP_FAILED
            assert read_json(output)["status"] == "ok"
            assert any(
                item.name.startswith(".hardware-qa-") for item in artifacts.iterdir()
            )


async def test_overall_deadline_cli_exits_one_with_operation_timeout() -> None:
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
            result = await run_python_code(
                _HOOKED_MAIN,
                [
                    "short_overall",
                    *hardware_args(
                        "snapshot",
                        port=server.port,
                        report=probe,
                        output=output,
                        timeout="5",
                    ),
                ],
                timeout=15.0,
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
            assert report["error_code"] == "operation_timeout"
            assert report["last_phase"] == "obd_read"
            assert report["cleanup_error"] is None
            candidates = {
                candidate["pid"]: candidate for candidate in report["obd"]["candidates"]
            }
            assert candidates["05"]["value"] == 0.0
            assert candidates["0C"]["read_status"] == "error"
            assert candidates["0C"]["value"] is None
            assert candidates["0C"]["measured_utc"].endswith("Z")
            assert candidates["0C"]["elapsed_ms"] >= 0
            assert candidates["0D"]["read_status"] == "not_attempted"
            assert report["steps"][-1]["phase"] == "obd_read"
            assert report["steps"][-1]["command"] == "010C"
            assert report["steps"][-1]["status"] == "error"
            assert report["steps"][-1]["error_code"] == "operation_timeout"


async def test_hanging_close_cli_exits_one_and_preserves_values() -> None:
    async with ScriptedElmServer(
        obd_script("08180000", scalars={"05": "28", "0C": "0000", "0D": "50"})
    ) as server:
        with external_tempdir() as directory:
            controls = directory / "controls"
            artifacts = directory / "artifacts"
            controls.mkdir()
            artifacts.mkdir()
            probe = write_probe_report(controls, server.port)
            output = artifacts / "snapshot.json"
            marker = controls / "closed.txt"
            result = await run_python_code(
                _HOOKED_MAIN,
                [
                    "hanging_close",
                    *hardware_args(
                        "snapshot",
                        port=server.port,
                        report=probe,
                        output=output,
                        timeout="5",
                    ),
                ],
                timeout=15.0,
                environment_extra={"HQ01_CLOSE_MARKER": str(marker)},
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
                "010D",
            ]
            report = read_json(output)
            assert report["status"] == "error"
            assert report["error_code"] == "operation_timeout"
            assert report["last_phase"] == "close"
            assert report["cleanup_error"] == "cleanup_failed"
            candidates = {
                candidate["pid"]: candidate for candidate in report["obd"]["candidates"]
            }
            assert candidates["05"]["value"] == 0.0
            assert candidates["0C"]["value"] == 0.0
            assert candidates["0D"]["value"] == 80.0
            assert marker.read_text(encoding="utf-8") == "closed"
            assert list(artifacts.iterdir()) == [output]
