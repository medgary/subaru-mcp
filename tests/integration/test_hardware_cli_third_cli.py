"""Third submission: child-process CLI checks for R2-R4."""

import pytest
from hardware_cli_helpers import (
    KLINE_NAME,
    ScriptedElmServer,
    closed_port,
    external_tempdir,
    hardware_args,
    obd_script,
    read_json,
    run_python_code,
    write_probe_report,
)

INTERRUPTED = "Hardware QA interrupted.\n"
CLEANUP_FAILED = "Hardware QA temporary report cleanup failed.\n"

_R2_CHILD = """\
import asyncio
import json
import os
import signal
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd() / "tests" / "unit"))

import subaru_mcp.hardware.cli as cli
import subaru_mcp.hardware.publication as publication
from subaru_mcp.exceptions import TransportError
from test_hardware_cli_lifecycle import snapshot_responses
from test_hardware_cli_support import ScriptedTransport

metrics_path = Path(os.environ["HQ01_THIRD_METRICS"])
args = sys.argv[1:]


class SignalAtClose(ScriptedTransport):
    def __init__(self, responses, *, close_gate):
        super().__init__(responses, close_gate=close_gate)
        self.signal_sent = False

    async def close(self):
        if not self.signal_sent:
            self.signal_sent = True
            handler = signal.getsignal(signal.SIGINT)
            handler(signal.SIGINT, None)
        try:
            await super().close()
        except asyncio.CancelledError:
            self.close_gate.set()
            raise


responses = snapshot_responses()
responses["010C"] = TransportError("PRIVATE-THIRD-TRANSPORT")
gate = asyncio.Event()
fake = SignalAtClose(responses, close_gate=gate)

tcp_calls = 0


def tcp_factory(*unused_args, **unused_kwargs):
    global tcp_calls
    tcp_calls += 1
    return fake


cli.TcpTransport = tcp_factory

cleanup_attempts = []
real_remove = publication._remove_staging


def counting_remove(staging):
    cleanup_attempts.append(str(staging))
    return real_remove(staging)


publication._remove_staging = counting_remove

publish_calls = []
real_publish = publication.PreparedPublication.publish


def counting_publish(self, report):
    publish_calls.append(report.get("status"))
    return real_publish(self, report)


publication.PreparedPublication.publish = counting_publish

output_path = Path(args[args.index("--output") + 1])
artifacts = output_path.parent


def snapshot_metrics():
    return {
        "tcp_calls": tcp_calls,
        "connect_calls": fake.connect_calls,
        "close_calls": fake.close_calls,
        "commands": list(fake.commands),
        "close_outcomes": list(fake.close_outcomes),
        "connected": fake.connected,
        "cleanup_attempts": len(cleanup_attempts),
        "publish_calls": len(publish_calls),
        "staging_dirs": sorted(
            item.name
            for item in artifacts.iterdir()
            if item.name.startswith(".hardware-qa-")
        ),
        "output_exists": output_path.exists(),
        "unhandled": None,
    }


try:
    code = cli.main(args)
except BaseException as exc:
    metrics = snapshot_metrics()
    metrics["unhandled"] = type(exc).__name__
    metrics_path.write_text(json.dumps(metrics), encoding="utf-8")
    raise
else:
    metrics = snapshot_metrics()
    metrics["exit"] = code
    metrics_path.write_text(json.dumps(metrics), encoding="utf-8")
    raise SystemExit(code)
"""

_R3_CHILD = """\
import os
import sys
from pathlib import Path

import subaru_mcp.hardware.cli as cli
import subaru_mcp.hardware.publication as publication

real_cleanup = publication.PreparedPublication.cleanup


def denied_cleanup(self):
    original = os.lstat
    staging = self.staging_directory

    def denied(path, *args, **kwargs):
        if Path(path) == staging:
            raise PermissionError("PRIVATE-THIRD-LSTAT")
        return original(path, *args, **kwargs)

    os.lstat = denied
    try:
        real_cleanup(self)
    finally:
        os.lstat = original


publication.PreparedPublication.cleanup = denied_cleanup
raise SystemExit(cli.main(sys.argv[1:]))
"""

_R4_CHILD = """\
import json
import os
import sys
from pathlib import Path

import subaru_mcp.hardware.cli as cli
import subaru_mcp.hardware.publication as publication

mode = sys.argv[1]
args = sys.argv[2:]
metrics_path = Path(os.environ["HQ01_THIRD_METRICS"])
fail_cleanup = os.environ.get("HQ01_THIRD_FAIL_CLEANUP") == "1"
output_path = Path(args[args.index("--output") + 1])
artifacts = output_path.parent

tcp_calls = 0


def tcp_factory(*unused_args, **unused_kwargs):
    global tcp_calls
    tcp_calls += 1
    raise AssertionError("PRIVATE-THIRD-TCP")


cli.TcpTransport = tcp_factory

publish_calls = []
real_publish = publication.PreparedPublication.publish


def counting_publish(self, report):
    publish_calls.append(report.get("status"))
    return real_publish(self, report)


publication.PreparedPublication.publish = counting_publish

cleanup_attempts = []
real_remove = publication._remove_staging


def counting_remove(staging):
    cleanup_attempts.append(str(staging))
    if fail_cleanup:
        original = os.lstat
        root = Path(staging).parent

        def denied(path, *lstat_args, **lstat_kwargs):
            candidate = Path(path)
            if candidate.parent == root and candidate.name.startswith(".hardware-qa-"):
                raise PermissionError("PRIVATE-THIRD-LSTAT")
            return original(path, *lstat_args, **lstat_kwargs)

        os.lstat = denied
        try:
            return real_remove(staging)
        finally:
            os.lstat = original
    return real_remove(staging)


publication._remove_staging = counting_remove

print_calls = 0
real_print = print


def guarded_print(*print_args, **print_kwargs):
    global print_calls
    print_calls += 1
    if mode == "warning" and print_calls == 1:
        raise KeyboardInterrupt("PRIVATE-THIRD-PRINT")
    return real_print(*print_args, **print_kwargs)


if mode == "warning":
    cli.print = guarded_print
elif mode == "constructor":

    def interrupt_init(self, output, staging_directory):
        raise KeyboardInterrupt("PRIVATE-THIRD-CONSTRUCTOR")

    publication.PreparedPublication.__init__ = interrupt_init
else:
    raise SystemExit(2)


def snapshot_metrics():
    return {
        "cleanup_attempts": len(cleanup_attempts),
        "staging_dirs": sorted(
            item.name
            for item in artifacts.iterdir()
            if item.name.startswith(".hardware-qa-")
        ),
        "output_exists": output_path.exists(),
        "publish_calls": len(publish_calls),
        "tcp_calls": tcp_calls,
        "print_calls": print_calls,
        "unhandled": None,
    }


try:
    code = cli.main(args)
except BaseException as exc:
    metrics = snapshot_metrics()
    metrics["unhandled"] = type(exc).__name__
    metrics_path.write_text(json.dumps(metrics), encoding="utf-8")
    raise
else:
    metrics = snapshot_metrics()
    metrics["exit"] = code
    metrics_path.write_text(json.dumps(metrics), encoding="utf-8")
    raise SystemExit(code)
"""

pytestmark = pytest.mark.asyncio


async def test_r2_cli_cancellation_during_first_close_exits_130_without_publish() -> (
    None
):
    port = await closed_port()
    with external_tempdir() as directory:
        controls = directory / "controls"
        artifacts = directory / "artifacts"
        controls.mkdir()
        artifacts.mkdir()
        probe = write_probe_report(controls, port)
        output = artifacts / "snapshot.json"
        metrics_path = controls / "metrics.json"
        result = await run_python_code(
            _R2_CHILD,
            hardware_args(
                "snapshot",
                port=port,
                report=probe,
                output=output,
                timeout="2.0",
            ),
            environment_extra={"HQ01_THIRD_METRICS": str(metrics_path)},
        )
        assert result.returncode == 130, result.stderr
        assert result.stdout == ""
        assert result.stderr == INTERRUPTED
        assert "PRIVATE-" not in result.stderr
        assert str(directory) not in result.stderr
        metrics = read_json(metrics_path)
        assert metrics["unhandled"] is None
        assert metrics["exit"] == 130
        assert metrics["tcp_calls"] == 1
        assert metrics["connect_calls"] == 1
        assert metrics["close_calls"] == 2
        assert metrics["close_outcomes"] == ["cancelled", "ok"]
        assert metrics["connected"] is False
        assert metrics["commands"] == [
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
        assert "010D" not in metrics["commands"]
        assert metrics["cleanup_attempts"] == 1
        assert metrics["publish_calls"] == 0
        assert metrics["staging_dirs"] == []
        assert metrics["output_exists"] is False
        assert list(artifacts.iterdir()) == []


async def test_r3_cli_unavailable_staging_check_reports_once_and_keeps_output() -> None:
    async with ScriptedElmServer(obd_script("08100000")) as server:
        with external_tempdir() as directory:
            controls = directory / "controls"
            artifacts = directory / "artifacts"
            controls.mkdir()
            artifacts.mkdir()
            probe = write_probe_report(controls, server.port)
            output = artifacts / "inventory.json"
            result = await run_python_code(
                _R3_CHILD,
                hardware_args(
                    "inventory",
                    port=server.port,
                    report=probe,
                    output=output,
                ),
            )
            assert result.returncode == 1, (result.stdout, result.stderr)
            assert result.stdout == ""
            assert result.stderr == CLEANUP_FAILED
            assert "PRIVATE-" not in result.stderr
            assert str(directory) not in result.stderr
            report = read_json(output)
            assert report["status"] == "ok"
            assert any(
                item.name.startswith(".hardware-qa-") for item in artifacts.iterdir()
            )
            assert server.connections == 1
            assert server.commands[:5] == ["ATI", "ATE0", "ATL0", "ATS0", "ATSP0"]


async def _run_r4_case(
    mode: str,
    *,
    fail_cleanup: bool,
    operation: str,
    confirm_ssm: str | None = None,
) -> tuple[int, str, str, dict[str, object]]:
    port = await closed_port()
    with external_tempdir() as directory:
        controls = directory / "controls"
        artifacts = directory / "artifacts"
        controls.mkdir()
        artifacts.mkdir()
        if mode == "warning":
            probe = write_probe_report(
                controls,
                port,
                name=KLINE_NAME,
                code="4",
                family="K-Line",
            )
        else:
            probe = write_probe_report(controls, port)
        output = artifacts / "result.json"
        metrics_path = controls / "metrics.json"
        result = await run_python_code(
            _R4_CHILD,
            [
                mode,
                *hardware_args(
                    operation,
                    port=port,
                    report=probe,
                    output=output,
                    confirm_ssm=confirm_ssm,
                ),
            ],
            environment_extra={
                "HQ01_THIRD_METRICS": str(metrics_path),
                "HQ01_THIRD_FAIL_CLEANUP": "1" if fail_cleanup else "0",
            },
        )
        metrics = read_json(metrics_path)
        return result.returncode, result.stdout, result.stderr, metrics


async def test_r4_constructor_interrupt_exits_130_and_cleans_staging() -> None:
    code, stdout, stderr, metrics = await _run_r4_case(
        "constructor", fail_cleanup=False, operation="inventory"
    )
    assert code == 130, stderr
    assert stdout == ""
    assert stderr == INTERRUPTED
    assert "Traceback" not in stderr
    assert "PRIVATE-" not in stderr
    assert metrics["unhandled"] is None
    assert metrics["exit"] == 130
    assert metrics["cleanup_attempts"] >= 1
    assert metrics["staging_dirs"] == []
    assert metrics["output_exists"] is False
    assert metrics["publish_calls"] == 0
    assert metrics["tcp_calls"] == 0


async def test_r4_constructor_interrupt_and_cleanup_failure_signals_residue() -> None:
    code, stdout, stderr, metrics = await _run_r4_case(
        "constructor", fail_cleanup=True, operation="inventory"
    )
    assert code == 130, stderr
    assert stdout == ""
    assert stderr == INTERRUPTED + CLEANUP_FAILED
    assert "Traceback" not in stderr
    assert "PRIVATE-" not in stderr
    assert metrics["unhandled"] is None
    assert metrics["exit"] == 130
    assert metrics["cleanup_attempts"] >= 1
    assert len(metrics["staging_dirs"]) == 1
    assert metrics["output_exists"] is False
    assert metrics["publish_calls"] == 0
    assert metrics["tcp_calls"] == 0


async def test_r4_kline_warning_interrupt_exits_130_and_cleans_staging() -> None:
    code, stdout, stderr, metrics = await _run_r4_case(
        "warning",
        fail_cleanup=False,
        operation="ssm-id",
        confirm_ssm="kline",
    )
    assert code == 130, stderr
    assert stdout == ""
    assert stderr == INTERRUPTED
    assert "Traceback" not in stderr
    assert "PRIVATE-" not in stderr
    assert metrics["unhandled"] is None
    assert metrics["exit"] == 130
    assert metrics["cleanup_attempts"] >= 1
    assert metrics["staging_dirs"] == []
    assert metrics["output_exists"] is False
    assert metrics["publish_calls"] == 0
    assert metrics["tcp_calls"] == 0
    assert metrics["print_calls"] >= 2


async def test_r4_kline_warning_interrupt_and_cleanup_failure_signals_residue() -> None:
    code, stdout, stderr, metrics = await _run_r4_case(
        "warning",
        fail_cleanup=True,
        operation="ssm-id",
        confirm_ssm="kline",
    )
    assert code == 130, stderr
    assert stdout == ""
    assert stderr == INTERRUPTED + CLEANUP_FAILED
    assert "Traceback" not in stderr
    assert "PRIVATE-" not in stderr
    assert metrics["unhandled"] is None
    assert metrics["exit"] == 130
    assert metrics["cleanup_attempts"] >= 1
    assert len(metrics["staging_dirs"]) == 1
    assert metrics["output_exists"] is False
    assert metrics["publish_calls"] == 0
    assert metrics["tcp_calls"] == 0
    assert metrics["print_calls"] >= 3
