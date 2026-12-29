"""Regression checks for Hardware QA completion and absolute deadlines."""

import asyncio
import json
from dataclasses import replace
from unittest.mock import Mock

import pytest
from test_hardware_cli_support import external_tempdir, make_config
from test_hardware_cli_third import (
    _background_tasks,
    _HangingStream,
    _open_with,
    _snapshot_responses,
)

from subaru_mcp.hardware import cli, publication
from subaru_mcp.hardware.config import Operation
from subaru_mcp.hardware.runner import run_operation
from subaru_mcp.transport.tcp import TcpTransport


class _Stream(_HangingStream):
    def __init__(self, mode: str, *, block: bool) -> None:
        super().__init__(block_close=block)
        self.mode = mode
        self.responses = _snapshot_responses()

    async def read(self, max_bytes: int = 4096) -> bytes:
        if self.mode == "eof" or (
            self.mode == "partial" and self.writes[-1] == b"010C\r"
        ):
            return b""
        if self.mode == "read":
            raise OSError("synthetic")
        if self.mode == "timeout":
            await asyncio.Future()
        response = self.responses[self.writes[-1].decode().strip()]
        assert isinstance(response, bytes)
        return response

    async def drain(self) -> None:
        if self.mode == "drain":
            raise OSError("synthetic")

    async def wait_closed(self) -> None:
        if self.mode == "close-error":
            raise OSError("synthetic")
        await super().wait_closed()


def _expire_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    """Advance this test loop past the overall budget, within the I/O limit."""
    loop = asyncio.get_running_loop()
    now = loop.time
    monkeypatch.setattr(loop, "time", lambda: now() + 2.0)


@pytest.mark.parametrize("ready", [True, False])
def test_absolute_budget_stops_cli_at_atsp0(
    ready: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    stream = _Stream("ok", block=False)
    read = stream.read

    async def respond(n: int) -> bytes:
        if stream.writes[-1] == b"ATSP0\r":
            # Resume the exchange before the supervisor runs its timer.
            asyncio.get_running_loop().call_soon(_expire_budget, monkeypatch)
            await asyncio.sleep(0)
        elif not ready:
            await asyncio.sleep(0)
        return await read(n)

    monkeypatch.setattr(stream, "read", respond)
    monkeypatch.setattr(asyncio, "open_connection", _open_with(stream))
    monkeypatch.setattr(cli, "RUN_DEADLINE_SECONDS", 1.0)
    with external_tempdir() as directory:
        cfg = replace(make_config(timeout=10), output=directory / "report.json")
        monkeypatch.setattr(cli, "parse_arguments", lambda args: cfg)
        code = cli.main([])
        report = json.loads(cfg.output.read_text("utf-8"))
    assert stream.writes == [b"ATI\r", b"ATE0\r", b"ATL0\r", b"ATS0\r", b"ATSP0\r"]
    assert code == 1
    assert report["status"] == "error"
    assert report["last_phase"] == "obd_select_protocol"
    assert (
        report["steps"][-1]["error_code"] == report["error_code"] == "operation_timeout"
    )
    assert report["cleanup_error"] is None
    assert stream.close_calls == 1 and not stream.abort_calls


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "stage", ["connect", "drain", "ATDPN", "010C", "close", "prior"]
)
async def test_absolute_budget_checks_ready_io(
    stage: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    stream = _Stream("eof" if stage == "prior" else "ok", block=False)
    read = stream.read
    opened = _open_with(stream)
    reads = []

    async def connect(*args: object, **kwargs: object) -> tuple[_Stream, _Stream]:
        pair = await opened(*args, **kwargs)
        if stage == "connect":
            _expire_budget(monkeypatch)
        return pair

    async def respond(n: int) -> bytes:
        command = stream.writes[-1].decode().strip()
        reads.append(command)
        if stage == command:
            _expire_budget(monkeypatch)
        return await read(n)

    async def expire() -> None:
        _expire_budget(monkeypatch)

    monkeypatch.setattr(asyncio, "open_connection", connect)
    monkeypatch.setattr(stream, "read", respond)
    if stage == "drain":
        monkeypatch.setattr(stream, "drain", expire)
    if stage in ("close", "prior"):
        monkeypatch.setattr(stream, "wait_closed", expire)
    transport = TcpTransport("127.0.0.1", 1, timeout=10)
    operation = Operation.SNAPSHOT if stage == "010C" else Operation.INVENTORY
    report = await run_operation(
        make_config(operation=operation, timeout=10), transport, overall_timeout=1
    )
    assert not transport.connected
    assert stream.close_calls == 1
    if stage == "prior":
        assert report["error_code"] == "disconnected"
        assert report["last_phase"] == "ATI"
        return
    assert report["error_code"] == "operation_timeout"
    assert report["status"] == ("partial" if stage in ("ATDPN", "010C") else "error")
    if stage == "connect":
        assert report["last_phase"] == "connect"
        assert stream.writes == []
    elif stage == "drain":
        assert stream.writes == [b"ATI\r"] and not reads
    elif stage == "close":
        assert report["last_phase"] == "close"
        assert report["cleanup_error"] == "cleanup_failed"
    elif stage == "ATDPN":
        assert report["last_phase"] == "protocol_check"
        assert report["protocol"]["confirmed"] is None
    else:
        assert report["last_phase"] == "obd_read"
        values = {row["pid"]: row["value"] for row in report["obd"]["candidates"]}
        assert values["05"] == 0.0 and values["0C"] is None


@pytest.mark.parametrize("mode", ["fast", "blocked", "close-error"])
def test_inventory_close_result_reaches_json_and_exit(
    mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    stream = _Stream(mode, block=mode == "blocked")
    monkeypatch.setattr(asyncio, "open_connection", _open_with(stream))
    with external_tempdir() as directory:
        cfg = replace(make_config(timeout=0.1), output=directory / "out.json")
        monkeypatch.setattr(cli, "parse_arguments", lambda args: cfg)
        code = cli.main([])
        report = json.loads(cfg.output.read_text("utf-8"))
        assert not list(directory.glob(".hardware-qa-*"))
    assert stream.close_calls == 1
    assert stream.abort_calls == int(mode != "fast")
    assert report["obd"]["pages"][0]["status"] == "ok"
    if mode == "fast":
        assert code == 0
        assert report["status"] == "ok"
        assert report["cleanup_error"] is None
    else:
        assert code == 1
        assert report["status"] == "error"
        assert report["last_phase"] == "close"
        assert report["error_code"] == report["cleanup_error"] == "cleanup_failed"


@pytest.mark.asyncio
@pytest.mark.parametrize("block", [False, True])
@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("eof", "disconnected"),
        ("read", "transport_error"),
        ("drain", "transport_error"),
        ("timeout", "timeout"),
    ],
)
async def test_first_failure_precedes_cleanup(
    mode: str, expected: str, block: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    stream = _Stream(mode, block=block)
    monkeypatch.setattr(asyncio, "open_connection", _open_with(stream))
    timeout = 0.1 if mode == "timeout" else 0.5
    transport = TcpTransport("127.0.0.1", 1, timeout=timeout)
    before = _background_tasks()
    report = await asyncio.wait_for(
        run_operation(
            make_config(timeout=timeout),
            transport,
            overall_timeout=0.16 if mode == "timeout" else 0.05,
        ),
        2,
    )
    assert stream.writes == [b"ATI\r"]
    assert stream.abort_calls == int(block)
    assert not transport.connected
    assert _background_tasks() <= before
    assert report["status"] == "error"
    assert report["last_phase"] == "ATI"
    assert report["error_code"] == report["steps"][-1]["error_code"] == expected
    assert report["cleanup_error"] == ("cleanup_failed" if block else None)


@pytest.mark.asyncio
async def test_partial_snapshot_survives_eof_and_close_abort(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stream = _Stream("partial", block=True)
    monkeypatch.setattr(asyncio, "open_connection", _open_with(stream))
    report = await run_operation(
        make_config(operation=Operation.SNAPSHOT),
        TcpTransport("127.0.0.1", 1),
        overall_timeout=0.1,
    )
    assert stream.writes[-2:] == [b"0105\r", b"010C\r"]
    assert stream.abort_calls == 1
    assert report["status"] == "partial"
    assert report["last_phase"] == "obd_read"
    assert report["error_code"] == "disconnected"
    assert report["cleanup_error"] == "cleanup_failed"
    values = {row["pid"]: row["value"] for row in report["obd"]["candidates"]}
    assert values["05"] == 0.0
    assert values["0C"] is None


@pytest.mark.asyncio
async def test_external_cancel_during_tcp_eof_close_still_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stream = _Stream("eof", block=True)
    monkeypatch.setattr(asyncio, "open_connection", _open_with(stream))
    transport = TcpTransport("127.0.0.1", 1)
    task = asyncio.create_task(run_operation(make_config(), transport))
    try:
        await asyncio.wait_for(stream.wait_closed_started.wait(), 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    assert stream.writes == [b"ATI\r"]
    assert stream.abort_calls == 1
    assert not transport.connected


@pytest.mark.asyncio
async def test_tcp_abort_observation_resets_only_on_reconnect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stream = _Stream("close-error", block=False)
    monkeypatch.setattr(asyncio, "open_connection", _open_with(stream))
    transport = TcpTransport("127.0.0.1", 1)
    await transport.connect()
    await transport.close()
    await transport.close()
    assert stream.abort_calls == 1
    assert transport.close_aborted
    fresh = _Stream("ok", block=False)
    monkeypatch.setattr(asyncio, "open_connection", _open_with(fresh))
    await transport.connect()
    try:
        assert not transport.close_aborted
    finally:
        await transport.close()
    assert not transport.close_aborted


@pytest.mark.asyncio
@pytest.mark.parametrize("yield_response", [True, False])
async def test_no_write_after_owner_cancels(
    yield_response: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    stream = _Stream("ok", block=False)
    read = stream.read
    accepted = []

    def cancel() -> None:
        accepted.append((len(stream.writes), task.cancel()))

    async def respond(n: int) -> bytes:
        if stream.writes[-1] == b"ATSP0\r":
            if yield_response:
                asyncio.get_running_loop().call_soon(cancel)
            else:
                cancel()
        if yield_response:
            await asyncio.sleep(0)
        return await read(n)

    monkeypatch.setattr(stream, "read", respond)
    monkeypatch.setattr(asyncio, "open_connection", _open_with(stream))
    transport = TcpTransport("127.0.0.1", 1)
    before = _background_tasks()
    task = asyncio.create_task(
        run_operation(
            make_config(operation=Operation.SNAPSHOT), transport, overall_timeout=1
        )
    )
    with pytest.raises(asyncio.CancelledError):
        await task
    assert accepted == [(5, True)]
    assert stream.writes == [b"ATI\r", b"ATE0\r", b"ATL0\r", b"ATS0\r", b"ATSP0\r"]
    assert stream.close_calls == 1
    assert not transport.connected
    assert _background_tasks() <= before


@pytest.mark.parametrize("blocked", [False, True])
def test_interrupt_converting_staging_path(
    blocked: bool, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with external_tempdir() as directory:
        cfg = replace(make_config(), output=directory / "out.json")
        monkeypatch.setattr(cli, "parse_arguments", lambda args: cfg)
        tcp = Mock()
        monkeypatch.setattr(cli, "TcpTransport", tcp)
        monkeypatch.setattr(publication, "Path", Mock(side_effect=KeyboardInterrupt))
        remove = Mock(wraps=publication._remove_staging)
        if blocked:
            remove.side_effect = publication.PublicationCleanupError()
        monkeypatch.setattr(publication, "_remove_staging", remove)
        assert cli.main([]) == 130
        tcp.assert_not_called()
        remove.assert_called_once()
        expected = "Hardware QA interrupted.\n"
        if blocked:
            expected += "Hardware QA temporary report cleanup failed.\n"
        assert capsys.readouterr().err == expected
        assert len(list(directory.glob(".hardware-qa-*"))) == int(blocked)
        assert not cfg.output.exists()
