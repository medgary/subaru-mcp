"""CLI-10 and CLI-11: failure preservation, cancellation, and publication."""

import asyncio
import json
from typing import Any

import pytest
from test_hardware_cli_support import (
    ScriptedTransport,
    adapter_responses,
    external_tempdir,
    make_config,
    prompt_line,
)

from subaru_mcp.exceptions import (
    TransportDisconnected,
    TransportError,
    TransportTimeout,
)
from subaru_mcp.hardware.config import Operation
from subaru_mcp.hardware.publication import PreparedPublication, PublicationError
from subaru_mcp.hardware.runner import RUN_DEADLINE_SECONDS, run_operation


def snapshot_responses() -> dict[str, bytes | BaseException | None]:
    responses: dict[str, bytes | BaseException | None] = adapter_responses()
    responses.update(
        {
            "0100": prompt_line("4100 08180000"),
            "ATDP": prompt_line("ISO 15765-4 (CAN 11/500)"),
            "ATDPN": prompt_line("A6"),
            "0105": prompt_line("410528"),
            "010C": prompt_line("410C0000"),
            "010D": prompt_line("410D50"),
        }
    )
    return responses


def test_run_deadline_is_sixty_seconds() -> None:
    assert RUN_DEADLINE_SECONDS == 60.0


def _background_tasks() -> set[asyncio.Task[Any]]:
    current = asyncio.current_task()
    return {
        task for task in asyncio.all_tasks() if task is not current and not task.done()
    }


async def _run_with_hang_guard(awaitable: Any, *, guard_timeout: float = 1.0) -> Any:
    task = asyncio.create_task(awaitable)
    done, _ = await asyncio.wait({task}, timeout=guard_timeout)
    if task in done:
        return task.result()
    try:
        for _ in range(10):
            task.cancel()
            done, _ = await asyncio.wait({task}, timeout=0.1)
            if task in done:
                break
        if task.done() and not task.cancelled():
            task.exception()
        raise AssertionError(
            f"operation did not finish within the {guard_timeout:.1f}s guard"
        )
    finally:
        if not task.done():
            task.cancel()


def _candidate(report: dict[str, Any], pid: str) -> dict[str, Any]:
    return next(item for item in report["obd"]["candidates"] if item["pid"] == pid)


def _obd_responses(
    mask: str, *, scalars: dict[str, bytes | BaseException | None] | None = None
) -> dict[str, bytes | BaseException | None]:
    responses: dict[str, bytes | BaseException | None] = adapter_responses()
    responses.update(
        {
            "0100": prompt_line(f"4100 {mask}"),
            "ATDP": prompt_line("ISO 15765-4 (CAN 11/500)"),
            "ATDPN": prompt_line("A6"),
        }
    )
    responses.update(scalars or {})
    return responses


@pytest.mark.asyncio
async def test_overall_deadline_during_first_page_marks_requested_page_unknown() -> (
    None
):
    responses = _obd_responses("08100000")
    responses["0100"] = None
    transport = ScriptedTransport(responses)
    report = await run_operation(
        make_config(operation=Operation.SNAPSHOT, timeout=1.0),
        transport,
        overall_timeout=0.05,
    )
    assert report["status"] == "error"
    assert report["error_code"] == "operation_timeout"
    assert report["cleanup_error"] is None
    assert report["last_phase"] == "obd_discovery"
    assert transport.commands == ["ATI", "ATE0", "ATL0", "ATS0", "ATSP0", "0100"]
    assert transport.commands.count("0100") == 1
    assert transport.commands.count("0120") == 0
    assert "ATDP" not in transport.commands
    assert report["obd"]["pages"] == [
        {
            "request_pid": "00",
            "range": "01-20",
            "status": "unknown",
            "bitmap": None,
        },
        {
            "request_pid": "20",
            "range": "21-40",
            "status": "skipped",
            "bitmap": None,
        },
    ]
    assert report["obd"]["advertised_pids"] == []
    assert report["obd"]["unregistered_advertised_pids"] == []
    assert report["obd"]["continuation"] == {
        "first_to_second": None,
        "second_to_third": None,
        "third_page_requested": False,
    }
    assert all(
        item["support"] == "unknown"
        and item["reason_code"] == "not_discovered"
        and item["read_status"] == "not_attempted"
        for item in report["obd"]["candidates"]
    )
    step = report["steps"][-1]
    assert step["phase"] == "obd_discovery"
    assert step["command"] == "0100"
    assert step["status"] == "error"
    assert step["error_code"] == "operation_timeout"
    assert step["completed_utc"].endswith("Z")
    assert step["elapsed_ms"] >= 0
    assert not transport.connected


@pytest.mark.asyncio
async def test_overall_deadline_during_second_page_preserves_first_mask() -> None:
    responses = _obd_responses("08100001")
    responses["0120"] = None
    transport = ScriptedTransport(responses)
    report = await run_operation(
        make_config(operation=Operation.SNAPSHOT, timeout=1.0),
        transport,
        overall_timeout=0.05,
    )
    assert report["status"] == "partial"
    assert report["error_code"] == "operation_timeout"
    assert report["cleanup_error"] is None
    assert report["last_phase"] == "obd_discovery"
    assert transport.commands == [
        "ATI",
        "ATE0",
        "ATL0",
        "ATS0",
        "ATSP0",
        "0100",
        "0120",
    ]
    assert report["obd"]["pages"] == [
        {
            "request_pid": "00",
            "range": "01-20",
            "status": "ok",
            "bitmap": "08100001",
        },
        {
            "request_pid": "20",
            "range": "21-40",
            "status": "unknown",
            "bitmap": None,
        },
    ]
    assert report["obd"]["advertised_pids"] == ["05", "0C"]
    assert report["obd"]["continuation"] == {
        "first_to_second": True,
        "second_to_third": None,
        "third_page_requested": False,
    }
    assert _candidate(report, "05")["support"] == "supported"
    assert _candidate(report, "05")["read_status"] == "not_attempted"
    assert _candidate(report, "0C")["support"] == "supported"
    assert _candidate(report, "0C")["read_status"] == "not_attempted"
    assert _candidate(report, "33")["support"] == "unknown"
    assert _candidate(report, "33")["reason_code"] == "second_bitmap_unavailable"
    assert _candidate(report, "33")["read_status"] == "not_attempted"
    assert _candidate(report, "04")["support"] == "unsupported"
    assert _candidate(report, "04")["read_status"] == "skipped"
    assert "0105" not in transport.commands
    assert "010C" not in transport.commands
    assert report["steps"][-1]["phase"] == "obd_discovery"
    assert report["steps"][-1]["command"] == "0120"
    assert report["steps"][-1]["status"] == "error"
    assert report["steps"][-1]["error_code"] == "operation_timeout"
    assert not transport.connected


@pytest.mark.asyncio
async def test_overall_deadline_during_second_scalar_preserves_confirmed_zero() -> None:
    responses = _obd_responses(
        "08100000",
        scalars={
            "0105": prompt_line("410528"),
            "010C": None,
        },
    )
    transport = ScriptedTransport(responses)
    report = await run_operation(
        make_config(operation=Operation.SNAPSHOT, timeout=1.0),
        transport,
        overall_timeout=0.06,
    )
    assert report["status"] == "partial"
    assert report["error_code"] == "operation_timeout"
    assert report["cleanup_error"] is None
    assert report["last_phase"] == "obd_read"
    assert transport.commands[-2:] == ["0105", "010C"]
    assert transport.commands.count("0105") == 1
    assert transport.commands.count("010C") == 1
    assert "010D" not in transport.commands
    assert _candidate(report, "05")["read_status"] == "ok"
    assert _candidate(report, "05")["value"] == 0.0
    interrupted = _candidate(report, "0C")
    assert interrupted["support"] == "supported"
    assert interrupted["read_status"] == "error"
    assert interrupted["value"] is None
    assert interrupted["measured_utc"].endswith("Z")
    assert interrupted["elapsed_ms"] >= 0
    assert report["steps"][-1]["phase"] == "obd_read"
    assert report["steps"][-1]["command"] == "010C"
    assert report["steps"][-1]["status"] == "error"
    assert report["steps"][-1]["error_code"] == "operation_timeout"
    assert report["steps"][-1]["elapsed_ms"] >= 0
    assert not transport.connected


@pytest.mark.asyncio
async def test_overall_deadline_leaves_remaining_supported_pid_not_attempted() -> None:
    responses = _obd_responses(
        "08180000",
        scalars={
            "0105": prompt_line("410528"),
            "010C": None,
            "010D": prompt_line("410D50"),
        },
    )
    transport = ScriptedTransport(responses)
    report = await run_operation(
        make_config(operation=Operation.SNAPSHOT, timeout=1.0),
        transport,
        overall_timeout=0.05,
    )
    assert report["status"] == "partial"
    assert report["error_code"] == "operation_timeout"
    assert transport.commands[-2:] == ["0105", "010C"]
    assert "010D" not in transport.commands
    assert _candidate(report, "0D")["support"] == "supported"
    assert _candidate(report, "0D")["read_status"] == "not_attempted"
    assert _candidate(report, "0D")["value"] is None
    assert _candidate(report, "0D")["measured_utc"] is None


@pytest.mark.asyncio
async def test_overall_deadline_on_first_scalar_is_error_without_previous_value() -> (
    None
):
    responses = _obd_responses(
        "08180000",
        scalars={
            "0105": None,
            "010C": prompt_line("410C0000"),
            "010D": prompt_line("410D50"),
        },
    )
    transport = ScriptedTransport(responses)
    report = await run_operation(
        make_config(operation=Operation.SNAPSHOT, timeout=1.0),
        transport,
        overall_timeout=0.05,
    )
    assert report["status"] == "error"
    assert report["error_code"] == "operation_timeout"
    assert report["last_phase"] == "obd_read"
    assert transport.commands[-1] == "0105"
    assert "010C" not in transport.commands
    interrupted = _candidate(report, "05")
    assert interrupted["read_status"] == "error"
    assert interrupted["value"] is None
    assert interrupted["measured_utc"].endswith("Z")
    assert interrupted["elapsed_ms"] >= 0
    assert _candidate(report, "0C")["read_status"] == "not_attempted"
    assert _candidate(report, "0D")["read_status"] == "not_attempted"
    assert report["steps"][-1]["phase"] == "obd_read"
    assert report["steps"][-1]["command"] == "0105"
    assert report["steps"][-1]["status"] == "error"
    assert report["steps"][-1]["error_code"] == "operation_timeout"


@pytest.mark.asyncio
async def test_normal_io_timeout_keeps_timeout_code_when_overall_budget_is_longer() -> (
    None
):
    responses = _obd_responses(
        "08100000",
        scalars={
            "0105": prompt_line("410528"),
            "010C": None,
        },
    )
    transport = ScriptedTransport(responses)
    report = await run_operation(
        make_config(operation=Operation.SNAPSHOT, timeout=0.02),
        transport,
        overall_timeout=2.0,
    )
    assert report["status"] == "partial"
    assert report["error_code"] == "timeout"
    assert report["error_code"] != "operation_timeout"
    assert report["cleanup_error"] is None
    assert report["last_phase"] == "obd_read"
    assert _candidate(report, "05")["value"] == 0.0
    assert _candidate(report, "0C")["read_status"] == "error"
    assert _candidate(report, "0C")["value"] is None
    assert report["steps"][-1]["phase"] == "obd_read"
    assert report["steps"][-1]["command"] == "010C"
    assert report["steps"][-1]["status"] == "error"
    assert report["steps"][-1]["error_code"] == "timeout"
    assert not transport.connected


@pytest.mark.asyncio
async def test_external_cancellation_during_scalar_propagates_after_cleanup() -> None:
    responses = _obd_responses(
        "08180000",
        scalars={
            "0105": prompt_line("410528"),
            "010C": None,
            "010D": prompt_line("410D50"),
        },
    )
    transport = ScriptedTransport(responses)
    task = asyncio.create_task(
        run_operation(
            make_config(operation=Operation.SNAPSHOT, timeout=5.0),
            transport,
            overall_timeout=5.0,
        )
    )
    async with asyncio.timeout(1.0):
        while "010C" not in transport.commands:
            await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.wait_for(transport.closed_event.wait(), 1.0)
    assert not transport.connected
    assert transport.commands[-2:] == ["0105", "010C"]
    assert "010D" not in transport.commands


@pytest.mark.asyncio
async def test_close_within_budget_is_normal_and_leaves_no_tasks() -> None:
    gate = asyncio.Event()
    transport = ScriptedTransport(snapshot_responses(), close_gate=gate)
    before = _background_tasks()
    task = asyncio.create_task(
        run_operation(
            make_config(operation=Operation.SNAPSHOT, timeout=1.0),
            transport,
            overall_timeout=2.0,
        )
    )
    await asyncio.wait_for(transport.close_started_event.wait(), 1.0)
    gate.set()
    report = await asyncio.wait_for(task, 1.0)
    await asyncio.sleep(0)
    assert report["status"] == "ok"
    assert report["last_phase"] == "complete"
    assert report["cleanup_error"] is None
    assert not transport.connected
    assert _background_tasks() <= before


@pytest.mark.asyncio
async def test_close_uses_remaining_overall_budget_and_reports_cleanup_timeout() -> (
    None
):
    gate = asyncio.Event()
    transport = ScriptedTransport(snapshot_responses(), close_gate=gate)
    before = _background_tasks()
    report = await _run_with_hang_guard(
        run_operation(
            make_config(operation=Operation.SNAPSHOT, timeout=1.0),
            transport,
            overall_timeout=0.05,
        )
    )
    await asyncio.sleep(0)
    assert report["status"] == "error"
    assert report["error_code"] == "operation_timeout"
    assert report["last_phase"] == "close"
    assert report["cleanup_error"] == "cleanup_failed"
    assert _candidate(report, "05")["value"] == 0.0
    assert _candidate(report, "0C")["value"] == 0.0
    assert _candidate(report, "0D")["value"] == 80.0
    assert transport.close_started_event.is_set()
    assert transport.close_cancelled_event.is_set()
    assert not transport.connected
    assert _background_tasks() <= before


@pytest.mark.asyncio
async def test_budget_exhausted_before_close_still_starts_release() -> None:
    gate = asyncio.Event()
    responses = snapshot_responses()
    responses["ATI"] = None
    transport = ScriptedTransport(responses, close_gate=gate)
    before = _background_tasks()
    report = await _run_with_hang_guard(
        run_operation(
            make_config(operation=Operation.SNAPSHOT, timeout=10.0),
            transport,
            overall_timeout=0.05,
        )
    )
    await asyncio.sleep(0)
    assert report["status"] == "error"
    assert report["error_code"] == "operation_timeout"
    assert report["last_phase"] == "ATI"
    assert report["cleanup_error"] == "cleanup_failed"
    assert transport.commands == ["ATI"]
    assert transport.close_started_event.is_set()
    assert transport.close_cancelled_event.is_set()
    assert not transport.connected
    assert _background_tasks() <= before


@pytest.mark.asyncio
async def test_previous_failure_remains_primary_when_close_budget_expires() -> None:
    gate = asyncio.Event()
    responses = snapshot_responses()
    responses["010C"] = prompt_line("NO DATA")
    transport = ScriptedTransport(responses, close_gate=gate)
    report = await _run_with_hang_guard(
        run_operation(
            make_config(operation=Operation.SNAPSHOT, timeout=1.0),
            transport,
            overall_timeout=0.08,
        )
    )
    assert report["status"] == "partial"
    assert report["error_code"] == "obd_pid_no_data"
    assert report["last_phase"] == "obd_read"
    assert report["cleanup_error"] == "cleanup_failed"
    assert _candidate(report, "05")["value"] == 0.0
    assert _candidate(report, "0C")["read_status"] == "no_data"
    assert not transport.connected


@pytest.mark.asyncio
async def test_external_cancellation_during_close_propagates_and_releases() -> None:
    gate = asyncio.Event()
    transport = ScriptedTransport(snapshot_responses(), close_gate=gate)
    before = _background_tasks()
    task = asyncio.create_task(
        run_operation(
            make_config(operation=Operation.SNAPSHOT, timeout=1.0),
            transport,
            overall_timeout=5.0,
        )
    )
    await asyncio.wait_for(transport.close_started_event.wait(), 1.0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0)
    assert transport.close_cancelled_event.is_set()
    assert not transport.connected
    assert _background_tasks() <= before


@pytest.mark.asyncio
async def test_first_close_failure_is_reported_even_when_second_close_succeeds() -> (
    None
):
    responses = _obd_responses(
        "08100000",
        scalars={
            "0105": prompt_line("410528"),
            "010C": TransportError("PRIVATE-READ-MARKER"),
        },
    )
    transport = ScriptedTransport(
        responses,
        close_errors=[TransportError("PRIVATE-FIRST-CLOSE-MARKER")],
    )
    report = await run_operation(
        make_config(operation=Operation.SNAPSHOT, timeout=1.0),
        transport,
        overall_timeout=5.0,
    )
    assert report["status"] == "partial"
    assert report["error_code"] == "transport_error"
    assert report["last_phase"] == "obd_read"
    assert report["cleanup_error"] == "cleanup_failed"
    assert transport.close_outcomes == ["TransportError", "ok"]
    assert transport.close_calls == 2
    assert _candidate(report, "05")["value"] == 0.0
    assert _candidate(report, "0C")["read_status"] == "error"
    assert _candidate(report, "0C")["value"] is None
    assert transport.commands[-2:] == ["0105", "010C"]
    assert "PRIVATE-READ-MARKER" not in repr(report)
    assert "PRIVATE-FIRST-CLOSE-MARKER" not in repr(report)


@pytest.mark.asyncio
async def test_single_close_failure_after_success_reports_cleanup_failed() -> None:
    transport = ScriptedTransport(
        snapshot_responses(),
        close_errors=[TransportError("PRIVATE-SINGLE-CLOSE-MARKER")],
    )
    report = await run_operation(
        make_config(operation=Operation.SNAPSHOT, timeout=1.0),
        transport,
        overall_timeout=2.0,
    )
    assert report["status"] == "error"
    assert report["error_code"] == "cleanup_failed"
    assert report["last_phase"] == "close"
    assert report["cleanup_error"] == "cleanup_failed"
    assert transport.close_outcomes == ["TransportError"]
    assert transport.close_calls == 1
    assert _candidate(report, "05")["value"] == 0.0
    assert _candidate(report, "0C")["value"] == 0.0
    assert _candidate(report, "0D")["value"] == 80.0
    assert transport.commands[-3:] == ["0105", "010C", "010D"]
    assert "PRIVATE-SINGLE-CLOSE-MARKER" not in repr(report)


@pytest.mark.asyncio
async def test_read_timeout_closes_once_without_retry_or_later_reads() -> None:
    responses = snapshot_responses()
    responses["010C"] = None
    transport = ScriptedTransport(responses)
    config = make_config(operation=Operation.SNAPSHOT, timeout=0.02)
    report = await run_operation(config, transport, overall_timeout=5.0)
    assert report["status"] == "partial"
    assert report["error_code"] == "timeout"
    assert report["cleanup_error"] is None
    assert transport.commands[-2:] == ["0105", "010C"]
    assert "010D" not in transport.commands
    assert transport.connect_calls == 1
    assert not transport.connected
    by_pid = {item["pid"]: item for item in report["obd"]["candidates"]}
    assert by_pid["05"]["value"] == 0.0
    assert by_pid["0C"]["read_status"] == "error"
    assert by_pid["0C"]["value"] is None
    assert by_pid["0D"]["read_status"] == "not_attempted"


@pytest.mark.asyncio
async def test_eof_during_scalar_read_closes_without_retry() -> None:
    responses = snapshot_responses()
    responses["010C"] = TransportDisconnected("PRIVATE-EOF-MARKER")
    transport = ScriptedTransport(responses)
    config = make_config(operation=Operation.SNAPSHOT, timeout=2.0)
    report = await run_operation(config, transport, overall_timeout=5.0)
    assert report["status"] == "partial"
    assert report["error_code"] == "disconnected"
    assert transport.commands[-2:] == ["0105", "010C"]
    assert "010D" not in transport.commands
    assert transport.connect_calls == 1
    assert not transport.connected
    assert "PRIVATE-EOF-MARKER" not in repr(report)
    by_pid = {item["pid"]: item for item in report["obd"]["candidates"]}
    assert by_pid["0C"]["read_status"] == "error"
    assert by_pid["0D"]["read_status"] == "not_attempted"


@pytest.mark.asyncio
async def test_connect_timeout_with_cleanup_failure_preserves_primary_code() -> None:
    transport = ScriptedTransport(
        {},
        connect_error=TransportTimeout("PRIVATE-CONNECT-MARKER"),
        close_error=RuntimeError("PRIVATE-CLOSE-MARKER"),
    )
    report = await run_operation(make_config(), transport)
    assert report["status"] == "error"
    assert report["error_code"] == "timeout"
    assert report["cleanup_error"] == "cleanup_failed"
    assert report["last_phase"] == "connect"
    assert transport.connect_calls == 1
    assert transport.commands == []
    assert "PRIVATE-CONNECT-MARKER" not in repr(report)
    assert "PRIVATE-CLOSE-MARKER" not in repr(report)


@pytest.mark.asyncio
async def test_cancellation_closes_transport_and_propagates() -> None:
    responses = snapshot_responses()
    responses["ATI"] = None
    transport = ScriptedTransport(responses)
    task = asyncio.create_task(
        run_operation(
            make_config(operation=Operation.SNAPSHOT, timeout=5.0),
            transport,
        )
    )
    await asyncio.wait_for(transport.command_event.wait(), 1.0)
    assert transport.commands == ["ATI"]
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.wait_for(transport.closed_event.wait(), 1.0)
    assert transport.commands == ["ATI"]
    assert transport.connect_calls == 1
    assert not transport.connected


@pytest.mark.asyncio
async def test_overall_deadline_returns_safe_error_and_closes() -> None:
    responses = snapshot_responses()
    responses["ATI"] = None
    transport = ScriptedTransport(responses)
    config = make_config(operation=Operation.SNAPSHOT, timeout=10.0)
    report = await run_operation(config, transport, overall_timeout=0.03)
    assert report["status"] == "error"
    assert report["error_code"] == "operation_timeout"
    assert report["cleanup_error"] is None
    assert report["last_phase"] == "ATI"
    assert transport.commands == ["ATI"]
    assert transport.connect_calls == 1
    assert not transport.connected


@pytest.mark.asyncio
async def test_unexpected_exception_is_safely_mapped_without_user_text() -> None:
    marker = "PRIVATE-INTERNAL-MARKER"
    transport = ScriptedTransport({})
    original_write = transport.write

    async def failing_write(data: bytes) -> None:
        if data == b"ATI\r":
            raise RuntimeError(marker)
        await original_write(data)

    transport.write = failing_write  # type: ignore[method-assign]
    report = await run_operation(make_config(), transport)
    assert report["status"] == "error"
    assert report["error_code"] == "internal_error"
    assert marker not in repr(report)
    assert transport.commands == []
    assert not transport.connected


def sample_report() -> dict[str, Any]:
    return {
        "schema_version": "hardware-qa/1",
        "run_id": "synthetic-run",
        "operation": "inventory",
        "started_utc": "2026-01-01T00:00:00.000000Z",
        "ended_utc": "2026-01-01T00:00:01.000000Z",
        "elapsed_ms": 1000.0,
        "status": "ok",
        "last_phase": "complete",
        "protocol": {
            "probe": {"code": "6", "automatic": True, "family": "CAN"},
            "confirmed": {"code": "6", "automatic": True, "family": "CAN"},
        },
        "steps": [],
        "obd": {
            "pages": [],
            "advertised_pids": [],
            "continuation": {},
            "candidates": [],
        },
        "ssm": None,
        "error_code": None,
        "cleanup_error": None,
    }


def test_publication_writes_utf8_json_without_replacing_and_cleans_staging() -> None:
    with external_tempdir() as directory:
        output = directory / "result.json"
        publication = PreparedPublication.prepare(output)
        assert publication.staging_directory.parent == directory
        assert publication.staging_directory != directory
        assert not output.exists()
        publication.publish(sample_report())
        publication.cleanup()
        assert list(directory.iterdir()) == [output]
        decoded = json.loads(output.read_text(encoding="utf-8"))
        assert decoded == sample_report()
        raw = output.read_bytes()
        raw.decode("utf-8")
        assert b"NaN" not in raw


def test_publication_never_replaces_file_created_after_preflight() -> None:
    with external_tempdir() as directory:
        output = directory / "raced.json"
        publication = PreparedPublication.prepare(output)
        output.write_text("sentinel", encoding="utf-8")
        try:
            with pytest.raises(PublicationError) as error:
                publication.publish(sample_report())
            assert str(error.value) == "Report publication failed"
        finally:
            publication.cleanup()
        assert output.read_text(encoding="utf-8") == "sentinel"
        assert list(directory.iterdir()) == [output]


def test_publication_refuses_non_finite_json_and_cleans_staging() -> None:
    with external_tempdir() as directory:
        output = directory / "nonfinite.json"
        publication = PreparedPublication.prepare(output)
        invalid = sample_report()
        invalid["elapsed_ms"] = float("nan")
        try:
            with pytest.raises(PublicationError):
                publication.publish(invalid)
        finally:
            publication.cleanup()
        assert not output.exists()
        assert list(directory.iterdir()) == []


def test_preflight_failure_cleans_its_own_staging(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with external_tempdir() as directory:
        output = directory / "result.json"

        def fail_link(source: Any, destination: Any) -> None:
            raise OSError("PRIVATE-LINK-MARKER")

        monkeypatch.setattr("subaru_mcp.hardware.publication.os.link", fail_link)
        with pytest.raises(PublicationError) as error:
            PreparedPublication.prepare(output)
        assert "PRIVATE-LINK-MARKER" not in str(error.value)
        assert not output.exists()
        assert list(directory.iterdir()) == []


def test_publication_paths_and_raw_errors_are_absent_from_safe_messages() -> None:
    with external_tempdir() as directory:
        output = directory / "PRIVATE-PATH-MARKER.json"
        output.write_text("sentinel", encoding="utf-8")
        with pytest.raises(PublicationError) as error:
            PreparedPublication.prepare(output)
        assert "PRIVATE-PATH-MARKER" not in str(error.value)
        assert str(directory) not in str(error.value)


def test_cleanup_failure_under_windows_lock_is_explicit_and_repeatable() -> None:
    with external_tempdir() as directory:
        output = directory / "raced.json"
        publication = PreparedPublication.prepare(output)
        output.write_text("sentinel", encoding="utf-8")
        try:
            with pytest.raises(PublicationError):
                publication.publish(sample_report())
            staged_report = publication.staging_directory / "report.json"
            assert staged_report.exists()
            handle = staged_report.open("rb")
            try:
                with pytest.raises(RuntimeError) as error:
                    publication.cleanup()
                assert "raced.json" not in str(error.value)
                assert str(directory) not in str(error.value)
                assert publication.staging_directory.exists()
                assert staged_report.exists()
            finally:
                handle.close()
            publication.cleanup()
            assert not publication.staging_directory.exists()
            assert output.read_text(encoding="utf-8") == "sentinel"
        finally:
            if publication.staging_directory.exists():
                publication.cleanup()


def test_cleanup_deletion_double_is_not_silent_and_can_be_retried(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with external_tempdir() as directory:
        output = directory / "result.json"
        publication = PreparedPublication.prepare(output)
        staged_report = publication.staging_directory / "report.json"
        staged_report.write_text("PRIVATE-STAGING-CONTENT", encoding="utf-8")

        def fail_rmtree(path: Any, *args: Any, **kwargs: Any) -> None:
            if kwargs.get("ignore_errors"):
                return
            raise OSError("PRIVATE-RMTREE-MARKER")

        with monkeypatch.context() as context:
            context.setattr(
                "subaru_mcp.hardware.publication.shutil.rmtree",
                fail_rmtree,
            )
            with pytest.raises(RuntimeError) as error:
                publication.cleanup()
            assert "PRIVATE-RMTREE-MARKER" not in str(error.value)
            assert str(directory) not in str(error.value)
            assert staged_report.exists()
        publication.cleanup()
        assert not publication.staging_directory.exists()
        assert not output.exists()


def test_prepare_cleanup_interrupt_marks_residue_on_exception(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with external_tempdir() as directory:
        output = directory / "result.json"

        def fail_link(source: Any, destination: Any) -> None:
            raise OSError("PRIVATE-LINK-MARKER")

        def interrupt_rmtree(path: Any, *args: Any, **kwargs: Any) -> None:
            raise KeyboardInterrupt("PRIVATE-CLEANUP-MARKER")

        with monkeypatch.context() as context:
            context.setattr("subaru_mcp.hardware.publication.os.link", fail_link)
            context.setattr(
                "subaru_mcp.hardware.publication.shutil.rmtree",
                interrupt_rmtree,
            )
            with pytest.raises(KeyboardInterrupt) as error:
                PreparedPublication.prepare(output)
            assert getattr(error.value, "cleanup_failed", False) is True
            assert "PRIVATE-LINK-MARKER" not in str(error.value)
            assert not output.exists()
            assert any(
                item.name.startswith(".hardware-qa-") for item in directory.iterdir()
            )
