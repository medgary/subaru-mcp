"""Exclusive local report publication with a destination-side preflight."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast


class PublicationError(RuntimeError):
    """A report publication failure with a safe, path-free message."""

    def __init__(
        self,
        message: str = "Report publication failed",
        *,
        cleanup_failed: bool = False,
    ) -> None:
        super().__init__(message)
        self.cleanup_failed = cleanup_failed


class PublicationCleanupError(RuntimeError):
    """A private staging directory could not be removed completely."""


def _path_status(path: Path | str) -> bool | None:
    """Return presence, or None when it cannot be established safely."""
    try:
        os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError:
        return None
    return True


def _remove_staging(staging: Path | str) -> None:
    status = _path_status(staging)
    if status is False:
        return
    if status is None:
        raise PublicationCleanupError("Report cleanup failed")
    try:
        shutil.rmtree(staging)
    except FileNotFoundError:
        if _path_status(staging) is False:
            return
        raise PublicationCleanupError("Report cleanup failed") from None
    except Exception:  # noqa: BLE001 - any deletion failure leaves private staging
        if _path_status(staging) is False:
            return
        raise PublicationCleanupError("Report cleanup failed") from None
    if _path_status(staging) is not False:
        raise PublicationCleanupError("Report cleanup failed")


def _cleanup_prepare_staging(staging: Path | str, error: BaseException) -> None:
    try:
        _remove_staging(staging)
    except PublicationCleanupError:
        cast(Any, error).cleanup_failed = True
    except BaseException as cleanup_error:
        if _path_status(staging) is not False:
            cast(Any, cleanup_error).cleanup_failed = True
        raise


class PreparedPublication:
    def __init__(self, output: Path, staging_directory: Path) -> None:
        self.output = output
        self.staging_directory = staging_directory

    @classmethod
    def prepare(cls, output: Path) -> PreparedPublication:
        staging: Path | str | None = None
        try:
            output_status = _path_status(output)
            if output_status is None:
                raise PublicationError("Report publication failed")
            if output_status:
                raise PublicationError("Report publication failed")
            staging = tempfile.mkdtemp(prefix=".hardware-qa-", dir=output.parent)
            staging = Path(staging)
            source = staging / "preflight-source"
            link = staging / "preflight-link"
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
            descriptor = os.open(source, flags, 0o600)
            try:
                os.write(descriptor, b"hardware-qa")
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
            os.link(source, link)
            source.unlink()
            link.unlink()
            return cls(output=output, staging_directory=staging)
        except PublicationError as error:
            if staging is not None:
                _cleanup_prepare_staging(staging, error)
            raise
        except (OSError, ValueError):
            publication_error = PublicationError("Report publication failed")
            if staging is not None:
                _cleanup_prepare_staging(staging, publication_error)
            raise publication_error from None
        except BaseException as error:
            if staging is not None:
                _cleanup_prepare_staging(staging, error)
            raise

    def publish(self, report: Mapping[str, Any]) -> None:
        staged = self.staging_directory / "report.json"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
        try:
            descriptor = os.open(staged, flags, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as file:
                json.dump(
                    report,
                    file,
                    ensure_ascii=False,
                    allow_nan=False,
                    indent=2,
                )
                file.write("\n")
                file.flush()
                os.fsync(file.fileno())
            os.link(staged, self.output)
        except (OSError, TypeError, ValueError, UnicodeError):
            raise PublicationError("Report publication failed") from None

    def cleanup(self) -> None:
        _remove_staging(self.staging_directory)

    def has_residue(self) -> bool:
        return _path_status(self.staging_directory) is not False
