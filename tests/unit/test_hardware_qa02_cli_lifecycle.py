"""Synchronous QA-02 CLI lifecycle without network or publication side effects."""

from __future__ import annotations

import asyncio
import dataclasses
from pathlib import Path
from typing import Any, ClassVar

import pytest
from hardware_qa02_support import external_tempdir, make_config

from subaru_mcp.hardware.publication import (
    PublicationCleanupError,
    PublicationError,
)
from subaru_mcp.hardware_qa02 import cli
from subaru_mcp.hardware_qa02.config import ConfigurationError
from subaru_mcp.hardware_qa02.profiles import Operation

INTERRUPTED = "Hardware QA interrupted.\n"
CLEANUP = "Hardware QA temporary report cleanup failed.\n"
PREFLIGHT = (
    "Hardware QA report publication is unavailable; no adapter connection was opened.\n"
)
PUBLICATION = "Hardware QA report publication failed; the operation may have run.\n"


def _install_cli(monkeypatch: pytest.MonkeyPatch) -> tuple[Any, list[Any]]:
    with external_tempdir() as directory:
        config = dataclasses.replace(
            make_config(Operation.ROUGHNESS_4),
            output=directory / "out.json",
        )
    transport_calls: list[Any] = []

    def transport_factory(*args: Any, **kwargs: Any) -> object:
        transport_calls.append((args, kwargs))
        return object()

    monkeypatch.setattr(cli, "parse_arguments", lambda _argv: config)
    monkeypatch.setattr(cli, "TcpTransport", transport_factory)
    return config, transport_calls


def _publication_class(
    *,
    prepare_error: BaseException | None = None,
    publish_error: BaseException | None = None,
    cleanup_error: BaseException | None = None,
    residue: bool = False,
) -> type[Any]:
    class FakePublication:
        prepare_calls: ClassVar[list[Path]] = []
        instances: ClassVar[list[Any]] = []

        def __init__(self) -> None:
            self.published: dict[str, Any] | None = None
            self.cleanup_calls = 0
            type(self).instances.append(self)

        @classmethod
        def prepare(cls, output: Path) -> Any:
            cls.prepare_calls.append(output)
            if prepare_error is not None:
                raise prepare_error
            return cls()

        def publish(self, report: dict[str, Any]) -> None:
            if publish_error is not None:
                raise publish_error
            self.published = report

        def cleanup(self) -> None:
            self.cleanup_calls += 1
            if cleanup_error is not None:
                raise cleanup_error

        def has_residue(self) -> bool:
            return residue

    return FakePublication


def _success_runner(report: dict[str, Any] | None = None) -> Any:
    async def runner(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {"status": "ok"} if report is None else report

    return runner


def test_success_publishes_and_returns_zero(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _config, calls = _install_cli(monkeypatch)
    publication_class = _publication_class()
    monkeypatch.setattr(cli, "PreparedPublication", publication_class)
    monkeypatch.setattr(cli, "run_operation", _success_runner())
    assert cli.main(["roughness-4"]) == 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
    assert len(calls) == 1
    assert publication_class.instances[0].published == {"status": "ok"}
    assert publication_class.instances[0].cleanup_calls == 1


def test_partial_report_still_publishes_but_exits_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _install_cli(monkeypatch)
    publication_class = _publication_class()
    monkeypatch.setattr(cli, "PreparedPublication", publication_class)
    monkeypatch.setattr(cli, "run_operation", _success_runner({"status": "partial"}))
    assert cli.main(["roughness-4"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "Hardware QA did not complete successfully.\n"
    assert publication_class.instances[0].published == {"status": "partial"}
    assert publication_class.instances[0].cleanup_calls == 1


def test_invalid_configuration_never_prepares_or_connects(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[Any] = []
    monkeypatch.setattr(
        cli,
        "parse_arguments",
        lambda _argv: (_ for _ in ()).throw(ConfigurationError("bad")),
    )
    monkeypatch.setattr(
        cli,
        "TcpTransport",
        lambda *a, **k: calls.append((a, k)),
    )
    assert cli.main(["roughness-4"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "Invalid local configuration.\n"
    assert calls == []


def test_keyboard_interrupt_before_network_returns_130(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[Any] = []
    monkeypatch.setattr(
        cli,
        "parse_arguments",
        lambda _argv: (_ for _ in ()).throw(KeyboardInterrupt()),
    )
    monkeypatch.setattr(
        cli,
        "TcpTransport",
        lambda *a, **k: calls.append((a, k)),
    )
    assert cli.main(["roughness-4"]) == 130
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == INTERRUPTED
    assert calls == []


def test_preflight_failure_does_not_construct_transport(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _config, calls = _install_cli(monkeypatch)
    publication_class = _publication_class(prepare_error=PublicationError("no"))
    monkeypatch.setattr(cli, "PreparedPublication", publication_class)
    monkeypatch.setattr(cli, "run_operation", _success_runner())
    assert cli.main(["roughness-4"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == PREFLIGHT
    assert calls == []


def test_keyboard_interrupt_during_preflight_returns_130_without_network(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _config, calls = _install_cli(monkeypatch)
    publication_class = _publication_class(prepare_error=KeyboardInterrupt())
    monkeypatch.setattr(cli, "PreparedPublication", publication_class)
    monkeypatch.setattr(cli, "run_operation", _success_runner())
    assert cli.main(["roughness-4"]) == 130
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == INTERRUPTED
    assert calls == []


def test_publication_failure_returns_one_and_cleans(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _config, calls = _install_cli(monkeypatch)
    publication_class = _publication_class(publish_error=PublicationError("no"))
    monkeypatch.setattr(cli, "PreparedPublication", publication_class)
    monkeypatch.setattr(cli, "run_operation", _success_runner())
    assert cli.main(["roughness-4"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == PUBLICATION
    assert len(calls) == 1
    assert publication_class.instances[0].cleanup_calls == 1


def test_keyboard_interrupt_during_publish_returns_130_and_cleans(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _install_cli(monkeypatch)
    publication_class = _publication_class(publish_error=KeyboardInterrupt())
    monkeypatch.setattr(cli, "PreparedPublication", publication_class)
    monkeypatch.setattr(cli, "run_operation", _success_runner())
    assert cli.main(["roughness-4"]) == 130
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == INTERRUPTED
    assert publication_class.instances[0].cleanup_calls == 1


def test_publication_race_preserves_existing_file_and_cleans_staging(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with external_tempdir() as directory:
        output = directory / "result.json"
        config = dataclasses.replace(
            make_config(Operation.ROUGHNESS_4),
            output=output,
        )
        monkeypatch.setattr(cli, "parse_arguments", lambda _argv: config)
        monkeypatch.setattr(cli, "TcpTransport", lambda *a, **k: object())

        async def racing_writer(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
            output.write_text("racing writer", encoding="utf-8")
            return {"status": "ok"}

        monkeypatch.setattr(cli, "run_operation", racing_writer)
        assert cli.main(["roughness-4"]) == 1
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err == PUBLICATION
        assert output.read_text(encoding="utf-8") == "racing writer"
        assert list(directory.iterdir()) == [output]


def test_cleanup_failure_returns_one_and_prints_safe_signal(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _install_cli(monkeypatch)
    publication_class = _publication_class(
        cleanup_error=PublicationCleanupError("residue")
    )
    monkeypatch.setattr(cli, "PreparedPublication", publication_class)
    monkeypatch.setattr(cli, "run_operation", _success_runner())
    assert cli.main(["roughness-4"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == CLEANUP


def test_keyboard_interrupt_during_run_returns_130_and_cleans(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _install_cli(monkeypatch)
    publication_class = _publication_class()
    monkeypatch.setattr(cli, "PreparedPublication", publication_class)

    async def interrupted(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "run_operation", interrupted)
    assert cli.main(["roughness-4"]) == 130
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == INTERRUPTED
    assert publication_class.instances[0].cleanup_calls == 1


def test_keyboard_interrupt_during_cleanup_reports_residue_and_130(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _install_cli(monkeypatch)
    publication_class = _publication_class(
        cleanup_error=KeyboardInterrupt(),
        residue=True,
    )
    monkeypatch.setattr(cli, "PreparedPublication", publication_class)
    monkeypatch.setattr(cli, "run_operation", _success_runner())
    assert cli.main(["roughness-4"]) == 130
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == INTERRUPTED + CLEANUP


def test_cancelled_error_inside_run_is_not_turned_into_timeout(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _install_cli(monkeypatch)
    publication_class = _publication_class()
    monkeypatch.setattr(cli, "PreparedPublication", publication_class)

    async def cancelled(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise asyncio.CancelledError

    monkeypatch.setattr(cli, "run_operation", cancelled)
    assert cli.main(["roughness-4"]) == 130
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == INTERRUPTED
    assert publication_class.instances[0].cleanup_calls == 1
