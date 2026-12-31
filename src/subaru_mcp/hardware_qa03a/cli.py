"""QA-03A command line: one manual segmented SSM2 group read."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Sequence
from typing import Any

from subaru_mcp.hardware.publication import (
    PreparedPublication,
    PublicationError,
)
from subaru_mcp.hardware_qa03a.config import (
    ConfigurationError,
    HelpRequested,
    parse_arguments,
    render_help,
)
from subaru_mcp.hardware_qa03a.runner import run, status_ok
from subaru_mcp.transport.tcp import TcpTransport

_INTERRUPTED = "QA-03A interrupted."
_FAILED = "QA-03A failed; no values were read."
_PUBLISH_FAILED = "QA-03A report publication failed."
_OUTCOME_TEXT = {
    "flow_control": "FC",
    "answered": "ответ",
    "silence": "молчание",
    "rejected": "отказ",
    "no_data": "нет данных",
    "timeout": "таймаут",
}
_STATUS_TEXT = {
    "ok": "значения получены",
    "rejected": "адаптер или ECU ответили отказом",
    "no_flow_control": "ECU не выдал flow control",
    "flow_control_wait": "ECU попросил подождать; обмен остановлен",
    "flow_control_overflow": "ECU сообщил о переполнении буфера",
    "window_missed": "окно flow control пропущено; второй кадр не отправлен",
    "no_answer": "ответа на продолжение нет",
    "bad_answer": "ответ не разобран",
    "error": "обмен не состоялся",
}


def main(argv: Sequence[str] | None = None) -> int:
    try:
        return _main(argv)
    except (KeyboardInterrupt, asyncio.CancelledError):
        print(_INTERRUPTED, file=sys.stderr)
        return 130


def _main(argv: Sequence[str] | None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    try:
        config = parse_arguments(arguments)
    except HelpRequested:
        sys.stdout.write(render_help())
        return 0
    except ConfigurationError as error:
        print(f"Invalid configuration: {error}", file=sys.stderr)
        return 2

    publication: PreparedPublication | None = None
    if config.output is not None:
        try:
            publication = PreparedPublication.prepare(config.output)
        except PublicationError:
            print(_PUBLISH_FAILED, file=sys.stderr)
            return 1

    report: dict[str, Any] | None = None
    try:
        transport = TcpTransport(config.host, config.port, timeout=config.timeout)
        report = asyncio.run(run(config, transport))
    except (KeyboardInterrupt, asyncio.CancelledError):
        print(_INTERRUPTED, file=sys.stderr)
        return 130
    except Exception:  # noqa: BLE001 - fixed message, no traceback
        print(_FAILED, file=sys.stderr)
        return 1
    finally:
        if report is None and publication is not None:
            publication.cleanup()

    _print_summary(report)
    if publication is not None:
        try:
            publication.publish(report)
        except PublicationError:
            print(_PUBLISH_FAILED, file=sys.stderr)
            return 1
        finally:
            publication.cleanup()
    return 0 if status_ok(report) else 1


def _timeout_text(command: str) -> str:
    """``ATST 64`` is sixty-four units of four milliseconds."""
    _, _, units = command.partition(" ")
    try:
        return f"{int(units, 16) * 4} мс"
    except ValueError:
        return command


def _print_summary(report: dict[str, Any]) -> None:
    status = report.get("status") or "error"
    print("QA-03A · ручная сегментация SSM2")
    identity = report.get("identity")
    if identity is None:
        print("идентичность: не получена, справка только")
    else:
        verdict = "полная" if identity["complete"] else "неполная"
        declared = identity["declared_length"]
        tail = "" if declared is None else f" из {declared}"
        notes = []
        if identity.get("padded"):
            notes.append("с паддингом")
        if identity["buffer_full"]:
            notes.append("BUFFER FULL")
        suffix = "" if not notes else ", " + ", ".join(notes)
        print(
            "идентичность: {received}{tail} байт, {verdict}{suffix}, "
            "sha256[:16]={sha}".format(
                received=identity["received_bytes"],
                tail=tail,
                verdict=verdict,
                suffix=suffix,
                sha=identity["sha256_16"],
            )
        )
    print("адреса: " + ", ".join(report.get("addresses") or []))
    flow = report.get("flow_control")
    if flow is not None:
        print(
            "flow control: {status}, block {block}, separation {separation}".format(
                status=flow["status"],
                block=flow["block_size"],
                separation=flow["separation_time"],
            )
        )
    if report.get("frames_sent") is not None:
        latency = report.get("latency_ms")
        suffix = "" if latency is None else f", задержка {latency} мс"
        print(f"кадров отправлено: {report['frames_sent']}{suffix}")
    outcomes = report.get("outcomes")
    if outcomes:
        print(
            "кадры: " + " → ".join(_OUTCOME_TEXT.get(item, item) for item in outcomes)
        )
    timeouts = report.get("timeouts")
    if timeouts:
        print("окна адаптера: " + ", ".join(_timeout_text(item) for item in timeouts))
    values = report.get("values")
    if values:
        print("значения: " + ", ".join(values))
    if report.get("error_code"):
        print(f"код ошибки: {report['error_code']}")
    print(f"статус: {status} — {_STATUS_TEXT.get(status, status)}")
