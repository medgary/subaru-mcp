"""QA-03B command line: the product group path, repeated."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Sequence
from typing import Any

from subaru_mcp.hardware.publication import PreparedPublication, PublicationError
from subaru_mcp.hardware_qa03b.config import (
    ConfigurationError,
    HelpRequested,
    parse_arguments,
    render_help,
)
from subaru_mcp.hardware_qa03b.runner import run, status_ok
from subaru_mcp.transport.tcp import TcpTransport

_INTERRUPTED = "QA-03B interrupted."
_FAILED = "QA-03B failed; no group read took place."
_PUBLISH_FAILED = "QA-03B report publication failed."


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
        report = asyncio.run(
            run(
                config,
                lambda: TcpTransport(config.host, config.port, timeout=config.timeout),
            )
        )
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


def _print_timings(sample: dict[str, Any], *, always: bool) -> None:
    """Frame marks of one read: always after a failure, otherwise on request."""
    timings = sample.get("timings") or []
    if not timings or (sample.get("status") == "ok" and not always):
        return
    marks = " ".join(f"{label}@{value}" for label, value in timings)
    gap = sample.get("gap_ms")
    prefix = "" if gap is None else f"пауза {gap} мс, "
    print(f"     тайминги: {prefix}{marks}")


def _print_summary(report: dict[str, Any]) -> None:
    print("QA-03B · групповое чтение продуктовым путём")
    identity = report.get("identity")
    if identity is None:
        print("идентичность: не получена; запуск не состоялся")
    else:
        verdict = "полная" if identity["complete"] else "неполная"
        declared = identity["declared_length"]
        tail = "" if declared is None else f" из {declared}"
        print(
            "идентичность: {received}{tail} байт, {verdict}, sha256[:16]={sha}".format(
                received=identity["received_bytes"],
                tail=tail,
                verdict=verdict,
                sha=identity["sha256_16"],
            )
        )
    parameters = report.get("parameters") or []
    for item in parameters:
        print(
            "параметр {id}: адрес {address}, ширина {width} байт".format(
                id=item["id"], address=item["address"], width=item["byte_length"]
            )
        )
    print("адреса обмена: " + ", ".join(report.get("addresses") or []))
    if report.get("period_ms") is not None:
        print(f"период между чтениями: {report['period_ms']} мс")
    samples = report.get("samples") or []
    for index, sample in enumerate(samples, start=1):
        outcomes = sample["outcomes"] or []
        values = sample["values"] or []
        assembled = sample.get("assembled") or []
        print(
            "{index:>2}. {status}, {latency} мс, кадров {frames}"
            "{values}{assembled}{outcomes}".format(
                index=index,
                status=sample["status"],
                latency=sample["latency_ms"],
                frames=sample["frames_sent"],
                values="" if not values else ", байты " + ", ".join(values),
                assembled=""
                if not assembled
                else ", значения "
                + ", ".join(f"{item['id']}={item['value']}" for item in assembled),
                outcomes="" if not outcomes else " (" + " → ".join(outcomes) + ")",
            )
        )
        _print_timings(sample, always=bool(report.get("timings_requested")))
    summary = report.get("summary")
    if summary is not None:
        print(
            "успешных чтений: {ok} из {count}, всего {failed} отказов".format(
                ok=summary["ok"], count=summary["count"], failed=summary["failed"]
            )
        )
        if summary["min_ms"] is not None:
            print(
                "задержка: минимум {low} мс, медиана {mid} мс, максимум {high} мс".format(
                    low=summary["min_ms"],
                    mid=summary["median_ms"],
                    high=summary["max_ms"],
                )
            )
        verdict = "соблюдён" if summary["period_respected"] else "нарушен"
        print(
            "период {period} мс: {verdict}, превышений {overruns}".format(
                period=summary["period_ms"],
                verdict=verdict,
                overruns=summary["overruns"],
            )
        )
    if any(not sample.get("restored", True) for sample in samples):
        print("внимание: адаптер не вернулся в ATCAF1; сессия закрыта")
    if report.get("error_code"):
        print(f"код ошибки: {report['error_code']}")
    for note in report.get("notes") or []:
        print(f"пометка: {note}")
    print(f"статус: {report['status']}")
