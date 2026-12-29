"""Synchronous Hardware QA-02 CLI entry point."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Sequence

from subaru_mcp.hardware.publication import (
    PreparedPublication,
    PublicationCleanupError,
    PublicationError,
)
from subaru_mcp.hardware_qa02.config import (
    ConfigurationError,
    HelpRequested,
    parse_arguments,
    render_help,
)
from subaru_mcp.hardware_qa02.report import DEADLINE_SECONDS
from subaru_mcp.hardware_qa02.runner import run_operation
from subaru_mcp.transport.tcp import TcpTransport

_INVALID_CONFIGURATION = "Invalid local configuration."
_INTERRUPTED = "Hardware QA interrupted."
_INCOMPLETE = "Hardware QA did not complete successfully."
_PREFLIGHT_FAILED = (
    "Hardware QA report publication is unavailable; no adapter connection was opened."
)
_PUBLICATION_FAILED = (
    "Hardware QA report publication failed; the operation may have run."
)
_CLEANUP_FAILED = "Hardware QA temporary report cleanup failed."
_FAILED = "Hardware QA failed."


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
    except ConfigurationError:
        print(_INVALID_CONFIGURATION, file=sys.stderr)
        return 2
    except Exception:  # noqa: BLE001 - never expose local values or tracebacks
        print(_FAILED, file=sys.stderr)
        return 1

    publication: PreparedPublication | None = None
    exit_code = 1
    interrupt_reported = False
    cleanup_failed = False
    try:
        try:
            publication = PreparedPublication.prepare(config.output)
        except (KeyboardInterrupt, asyncio.CancelledError) as error:
            print(_INTERRUPTED, file=sys.stderr)
            interrupt_reported = True
            exit_code = 130
            if getattr(error, "cleanup_failed", False):
                print(_CLEANUP_FAILED, file=sys.stderr)
                cleanup_failed = True
        except PublicationError as error:
            print(_PREFLIGHT_FAILED, file=sys.stderr)
            exit_code = 1
            if error.cleanup_failed:
                print(_CLEANUP_FAILED, file=sys.stderr)
                cleanup_failed = True
        except Exception as error:  # noqa: BLE001 - safe fixed message
            print(_FAILED, file=sys.stderr)
            exit_code = 1
            if getattr(error, "cleanup_failed", False):
                print(_CLEANUP_FAILED, file=sys.stderr)
                cleanup_failed = True
        else:
            try:
                transport = TcpTransport(
                    config.host,
                    config.port,
                    timeout=config.timeout,
                )
                report = asyncio.run(
                    run_operation(
                        config,
                        transport,
                        overall_timeout=DEADLINE_SECONDS,
                    )
                )
                try:
                    publication.publish(report)
                except PublicationError:
                    print(_PUBLICATION_FAILED, file=sys.stderr)
                    exit_code = 1
                else:
                    if report["status"] == "ok":
                        exit_code = 0
                    else:
                        print(_INCOMPLETE, file=sys.stderr)
                        exit_code = 1
            except (KeyboardInterrupt, asyncio.CancelledError):
                if not interrupt_reported:
                    print(_INTERRUPTED, file=sys.stderr)
                    interrupt_reported = True
                exit_code = 130
            except Exception:  # noqa: BLE001 - safe fixed message, no traceback
                print(_FAILED, file=sys.stderr)
                exit_code = 1
    finally:
        if publication is not None:
            try:
                publication.cleanup()
            except PublicationCleanupError:
                print(_CLEANUP_FAILED, file=sys.stderr)
                cleanup_failed = True
                if exit_code == 0:
                    exit_code = 1
            except (KeyboardInterrupt, asyncio.CancelledError):
                if not interrupt_reported:
                    print(_INTERRUPTED, file=sys.stderr)
                    interrupt_reported = True
                exit_code = 130
                try:
                    residue = publication.has_residue()
                except Exception:  # noqa: BLE001 - fail closed on residue check
                    residue = True
                if residue:
                    print(_CLEANUP_FAILED, file=sys.stderr)
                    cleanup_failed = True
            except Exception:  # noqa: BLE001 - never lose a cleanup failure
                print(_CLEANUP_FAILED, file=sys.stderr)
                cleanup_failed = True
                if exit_code == 0:
                    exit_code = 1
        if cleanup_failed and exit_code == 0:
            exit_code = 1
    return exit_code
