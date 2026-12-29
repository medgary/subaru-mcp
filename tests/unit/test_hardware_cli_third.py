"""Third submission: internal-close timing, cancellation, and staging checks."""

import asyncio
import os
import shutil
from pathlib import Path
from typing import Any

import pytest
from test_hardware_cli_support import (
    ScriptedTransport,
    adapter_responses,
    external_tempdir,
    make_config,
    prompt_line,
)

from subaru_mcp.exceptions import TransportError
from subaru_mcp.hardware import publication
from subaru_mcp.hardware.config import Operation
from subaru_mcp.hardware.publication import PreparedPublication, PublicationError
from subaru_mcp.hardware.runner import run_operation
from subaru_mcp.transport.tcp import TcpTransport


def _background_tasks() -> set[asyncio.Task[Any]]:
    current = asyncio.current_task()
    return {
        task for task in asyncio.all_tasks() if task is not current and not task.done()
    }


async def _settle(task: asyncio.Task[Any]) -> None:
    for _ in range(5):
        if task.done():
            break
        task.cancel()
        await asyncio.wait({task}, timeout=0.5)
    if task.done() and not task.cancelled():
        task.exception()


def _snapshot_responses() -> dict[str, bytes | BaseException | None]:
    responses: dict[str, bytes | BaseException | None] = adapter_responses()
    responses.update(
        {
            "0100": prompt_line("4100 08100000"),
            "ATDP": prompt_line("ISO 15765-4 (CAN 11/500)"),
            "ATDPN": prompt_line("A6"),
            "0105": prompt_line("410528"),
            "010C": prompt_line("410C0000"),
            "010D": prompt_line("410D50"),
        }
    )
    return responses


class _HangingStream:
    """Reader/writer pair whose blocked methods expose cancellation and abort."""

    def __init__(self, *, block_drain: bool = False, block_close: bool = True) -> None:
        self.block_drain = block_drain
        self.block_close = block_close
        self.read_started = asyncio.Event()
        self.read_cancelled = asyncio.Event()
        self.drain_started = asyncio.Event()
        self.drain_cancelled = asyncio.Event()
        self.close_called = asyncio.Event()
        self.wait_closed_started = asyncio.Event()
        self.wait_closed_cancelled = asyncio.Event()
        self.aborted = asyncio.Event()
        self.writes: list[bytes] = []
        self.open_calls = 0
        self.close_calls = 0
        self.abort_calls = 0
        self.closed = False
        self.transport = self

    def is_closing(self) -> bool:
        return self.closed

    def write(self, data: bytes) -> None:
        self.writes.append(data)

    async def drain(self) -> None:
        self.drain_started.set()
        if self.block_drain:
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                self.drain_cancelled.set()
                raise

    async def read(self, max_bytes: int = 4096) -> bytes:
        self.read_started.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            self.read_cancelled.set()
            raise
        raise AssertionError("unreachable")

    def close(self) -> None:
        self.close_calls += 1
        self.closed = True
        self.close_called.set()

    async def wait_closed(self) -> None:
        self.wait_closed_started.set()
        if self.block_close:
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                self.wait_closed_cancelled.set()
                raise
        self.closed = True

    def abort(self) -> None:
        self.abort_calls += 1
        self.closed = True
        self.aborted.set()


def _open_with(stream: _HangingStream) -> Any:
    async def open_connection(*args: Any, **kwargs: Any) -> tuple[Any, Any]:
        stream.open_calls += 1
        return stream, stream

    return open_connection


@pytest.mark.asyncio
async def test_r1_blocked_read_internal_close_stays_within_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stream = _HangingStream()
    monkeypatch.setattr(asyncio, "open_connection", _open_with(stream))
    transport = TcpTransport("127.0.0.1", 1, timeout=0.5)
    before = _background_tasks()
    task = asyncio.create_task(
        run_operation(
            make_config(timeout=0.5),
            transport,
            overall_timeout=0.05,
        )
    )
    try:
        await asyncio.wait_for(stream.read_started.wait(), 1.0)
        await asyncio.wait_for(stream.wait_closed_started.wait(), 1.0)
        done, _ = await asyncio.wait({task}, timeout=0.2)
        assert task in done, "internal close outlived the remaining overall budget"
        report = task.result()
    finally:
        await _settle(task)
    await asyncio.sleep(0)

    assert report["status"] == "error"
    assert report["error_code"] == "operation_timeout"
    assert report["cleanup_error"] == "cleanup_failed"
    assert report["last_phase"] == "ATI"
    assert stream.open_calls == 1
    assert stream.writes == [b"ATI\r"]
    assert stream.read_cancelled.is_set()
    assert stream.close_calls == 1
    assert stream.wait_closed_cancelled.is_set()
    assert stream.abort_calls == 1
    assert stream.closed
    assert not transport.connected
    assert _background_tasks() <= before


@pytest.mark.asyncio
async def test_r1_blocked_drain_internal_close_stays_within_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stream = _HangingStream(block_drain=True)
    monkeypatch.setattr(asyncio, "open_connection", _open_with(stream))
    transport = TcpTransport("127.0.0.1", 1, timeout=0.5)
    before = _background_tasks()
    task = asyncio.create_task(
        run_operation(
            make_config(timeout=0.5),
            transport,
            overall_timeout=0.05,
        )
    )
    try:
        await asyncio.wait_for(stream.drain_started.wait(), 1.0)
        await asyncio.wait_for(stream.wait_closed_started.wait(), 1.0)
        done, _ = await asyncio.wait({task}, timeout=0.2)
        assert task in done, "internal close outlived the remaining overall budget"
        report = task.result()
    finally:
        await _settle(task)
    await asyncio.sleep(0)

    assert report["status"] == "error"
    assert report["error_code"] == "operation_timeout"
    assert report["cleanup_error"] == "cleanup_failed"
    assert report["last_phase"] == "ATI"
    assert stream.open_calls == 1
    assert stream.writes == [b"ATI\r"]
    assert stream.drain_cancelled.is_set()
    assert stream.close_calls == 1
    assert stream.wait_closed_cancelled.is_set()
    assert stream.abort_calls == 1
    assert stream.closed
    assert not transport.connected
    assert _background_tasks() <= before


@pytest.mark.asyncio
async def test_r1_fast_close_after_deadline_is_not_cleanup_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stream = _HangingStream(block_close=False)
    monkeypatch.setattr(asyncio, "open_connection", _open_with(stream))
    transport = TcpTransport("127.0.0.1", 1, timeout=0.5)
    report = await asyncio.wait_for(
        run_operation(
            make_config(timeout=0.5),
            transport,
            overall_timeout=0.05,
        ),
        1.0,
    )
    assert report["status"] == "error"
    assert report["error_code"] == "operation_timeout"
    assert report["cleanup_error"] is None
    assert report["last_phase"] == "ATI"
    assert stream.open_calls == 1
    assert stream.wait_closed_started.is_set()
    assert not stream.wait_closed_cancelled.is_set()
    assert stream.abort_calls == 0
    assert not transport.connected


@pytest.mark.asyncio
async def test_r1_io_timeout_before_overall_is_preserved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stream = _HangingStream(block_close=False)
    monkeypatch.setattr(asyncio, "open_connection", _open_with(stream))
    transport = TcpTransport("127.0.0.1", 1, timeout=0.02)
    report = await asyncio.wait_for(
        run_operation(
            make_config(timeout=0.5),
            transport,
            overall_timeout=1.0,
        ),
        1.0,
    )
    assert report["status"] == "error"
    assert report["error_code"] == "timeout"
    assert report["cleanup_error"] is None
    assert report["last_phase"] == "ATI"
    assert stream.open_calls == 1
    assert stream.wait_closed_started.is_set()
    assert not stream.wait_closed_cancelled.is_set()
    assert stream.abort_calls == 0
    assert not transport.connected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "primary",
    [TransportError("PRIVATE-PRIMARY-MARKER"), b"\xff\r>"],
    ids=["transport-error", "non-ascii"],
)
async def test_r2_external_cancel_during_first_close_propagates(
    primary: BaseException | bytes,
) -> None:
    responses = _snapshot_responses()
    responses["010C"] = primary
    gate = asyncio.Event()
    transport = ScriptedTransport(responses, close_gate=gate)
    before = _background_tasks()
    task = asyncio.create_task(
        run_operation(
            make_config(operation=Operation.SNAPSHOT, timeout=1.0),
            transport,
            overall_timeout=5.0,
        )
    )
    try:
        await asyncio.wait_for(transport.close_started_event.wait(), 1.0)
        task.cancel()
        await asyncio.wait_for(transport.close_cancelled_event.wait(), 1.0)
        gate.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 1.0)
        assert task.cancelled()
    finally:
        gate.set()
        await _settle(task)
    await asyncio.sleep(0)

    assert transport.close_outcomes == ["cancelled", "ok"]
    assert transport.close_calls == 2
    assert not transport.connected
    assert transport.commands == [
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
    assert "010D" not in transport.commands
    assert _background_tasks() <= before


def test_r3_denied_staging_lstat_is_cleanup_failure_and_recoverable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with external_tempdir() as directory:
        output = directory / "result.json"
        publication_obj = PreparedPublication.prepare(output)
        publication_obj.publish({"status": "ok"})
        output_before = output.read_bytes()
        staging = publication_obj.staging_directory
        staged = staging / "report.json"
        original_lstat = os.lstat

        def denied(path: os.PathLike[str] | str, *args: Any, **kwargs: Any) -> Any:
            if Path(path) == staging:
                raise PermissionError("PRIVATE-LSTAT")
            return original_lstat(path, *args, **kwargs)

        with monkeypatch.context() as context:
            context.setattr(os, "lstat", denied)
            assert publication_obj.has_residue() is True
            with pytest.raises(RuntimeError) as error:
                publication_obj.cleanup()
            assert "PRIVATE-LSTAT" not in str(error.value)
            assert str(directory) not in str(error.value)
            assert staged.exists()
            assert output.exists()
        publication_obj.cleanup()
        assert not staging.exists()
        assert output.read_bytes() == output_before


def test_r3_unknown_presence_after_removal_is_not_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with external_tempdir() as directory:
        output = directory / "result.json"
        publication_obj = PreparedPublication.prepare(output)
        publication_obj.publish({"status": "ok"})
        staging = publication_obj.staging_directory
        real_rmtree = shutil.rmtree
        real_lstat = os.lstat

        def denied(path: os.PathLike[str] | str, *args: Any, **kwargs: Any) -> Any:
            if Path(path) == staging:
                raise PermissionError("PRIVATE-LSTAT")
            return real_lstat(path, *args, **kwargs)

        with monkeypatch.context() as context:

            def remove_then_deny(path: Any, *args: Any, **kwargs: Any) -> None:
                real_rmtree(path, *args, **kwargs)
                context.setattr(os, "lstat", denied)

            context.setattr(publication.shutil, "rmtree", remove_then_deny)
            with pytest.raises(RuntimeError) as error:
                publication_obj.cleanup()
            assert "PRIVATE-LSTAT" not in str(error.value)
        assert not staging.exists()
        assert publication_obj.has_residue() is False
        publication_obj.cleanup()
        assert output.exists()


def test_r3_unknown_presence_after_rmtree_error_is_not_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with external_tempdir() as directory:
        output = directory / "result.json"
        publication_obj = PreparedPublication.prepare(output)
        publication_obj.publish({"status": "ok"})
        staging = publication_obj.staging_directory
        real_lstat = os.lstat

        def denied(path: os.PathLike[str] | str, *args: Any, **kwargs: Any) -> Any:
            if Path(path) == staging:
                raise PermissionError("PRIVATE-LSTAT")
            return real_lstat(path, *args, **kwargs)

        with monkeypatch.context() as context:

            def fail_rmtree(path: Any, *args: Any, **kwargs: Any) -> None:
                context.setattr(os, "lstat", denied)
                raise OSError("PRIVATE-RMTREE")

            context.setattr(publication.shutil, "rmtree", fail_rmtree)
            with pytest.raises(RuntimeError) as error:
                publication_obj.cleanup()
            assert "PRIVATE-RMTREE" not in str(error.value)
            assert staging.exists()
        publication_obj.cleanup()
        assert not staging.exists()
        assert output.exists()


def test_r3_automatic_prepare_cleanup_reports_unknown_residue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with external_tempdir() as directory:
        output = directory / "result.json"
        original_lstat = os.lstat
        link_failed = {"value": False}

        def fail_link(*args: Any, **kwargs: Any) -> None:
            link_failed["value"] = True
            raise OSError("PRIVATE-LINK")

        def denied(path: os.PathLike[str] | str, *args: Any, **kwargs: Any) -> Any:
            candidate = Path(path)
            if (
                link_failed["value"]
                and candidate.parent == directory
                and candidate.name.startswith(".hardware-qa-")
            ):
                raise PermissionError("PRIVATE-LSTAT")
            return original_lstat(path, *args, **kwargs)

        with monkeypatch.context() as context:
            context.setattr(publication.os, "link", fail_link)
            context.setattr(os, "lstat", denied)
            with pytest.raises(PublicationError) as error:
                PreparedPublication.prepare(output)
            assert error.value.cleanup_failed is True
            assert "PRIVATE-" not in str(error.value)
            assert str(directory) not in str(error.value)
            assert not output.exists()
            assert any(
                item.startswith(".hardware-qa-") for item in os.listdir(directory)
            )


def test_r3_disappeared_staging_is_confirmed_absent() -> None:
    with external_tempdir() as directory:
        output = directory / "result.json"
        publication_obj = PreparedPublication.prepare(output)
        publication_obj.publish({"status": "ok"})
        shutil.rmtree(publication_obj.staging_directory)
        assert publication_obj.has_residue() is False
        publication_obj.cleanup()
        assert publication_obj.has_residue() is False
        assert output.exists()
