"""Archive read models and lossless SQLite representations of telemetry."""

import json
import math
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from subaru_mcp.collector.model import SessionState
from subaru_mcp.registry.model import Priority, Protocol
from subaru_mcp.telemetry.model import TelemetrySample
from subaru_mcp.telemetry.quality import (
    DataQuality,
    FailureKind,
    TelemetryFailure,
    TelemetryRecord,
    quality_of,
)

ArchiveStatus = Literal["open", "finalized", "incomplete"]
RawPayload = bytes | tuple[str, ...] | None
RawColumns = tuple[str, bytes | None, str | None]
NumberColumns = tuple[int | None, float | None]
_MAX_INT64 = 2**63 - 1


@dataclass(frozen=True)
class ArchivedSession:
    session_id: str
    protocol: Protocol
    archive_status: ArchiveStatus
    started_utc: datetime | None
    finished_utc: datetime | None
    collector_state: SessionState | None
    failure_reason: str | None
    archive_error: str | None


@dataclass(frozen=True)
class ArchivedProfileTask:
    parameter_id: str
    interval_ns: int
    priority: Priority
    unit: str
    address: int
    byte_length: int
    conversion: str
    source: str


@dataclass(frozen=True)
class ArchivedRevision:
    revision: int
    effective_from_sequence: int
    applied_monotonic_ns: int | None
    tasks: tuple[ArchivedProfileTask, ...]


@dataclass(frozen=True)
class ArchivedPoll:
    record: TelemetryRecord
    revision: int
    quality: DataQuality

    @property
    def started_monotonic_ns(self) -> int:
        return self.record.monotonic_ns - self.record.latency_ns


def sqlite_int(value: int, field: str, *, minimum: int = 0) -> int:
    if type(value) is not int or not minimum <= value <= _MAX_INT64:
        raise ValueError(f"{field} is outside the SQLite integer range")
    return value


def number_columns(value: float) -> NumberColumns:
    if type(value) is int:
        return sqlite_int(value, "numeric value", minimum=-(2**63)), None
    if type(value) is not float or not math.isfinite(value):
        raise ValueError("Invalid archived numeric value")
    return None, value


def decode_number(integer: int | None, real: float | None) -> float:
    if integer is not None and real is None:
        return integer
    if integer is None and real is not None:
        return real
    raise ValueError("Invalid archived numeric value")


def utc_text(value: datetime) -> str:
    if not isinstance(value, datetime) or value.utcoffset() != timedelta(0):
        raise ValueError("Archive timestamps must have zero UTC offset")
    return value.isoformat(timespec="microseconds")


def optional_utc_text(value: datetime | None) -> str | None:
    return utc_text(value) if value is not None else None


def decode_utc(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value is not None else None


def raw_columns(raw: RawPayload) -> RawColumns:
    if raw is None:
        return "none", None, None
    if isinstance(raw, bytes):
        return "ssm_bytes", raw, None
    return "obd_lines", None, json.dumps(raw, ensure_ascii=True, separators=(",", ":"))


def _decode_raw(row: sqlite3.Row, protocol: Protocol) -> RawPayload:
    kind, blob, text = row["raw_kind"], row["raw_blob"], row["raw_text"]
    if kind == "none" and blob is None and text is None:
        return None
    if kind == "ssm_bytes" and protocol is Protocol.SSM and isinstance(blob, bytes):
        return blob
    if kind == "obd_lines" and protocol is Protocol.OBD and isinstance(text, str):
        lines: object = json.loads(text)
        if isinstance(lines, list) and all(isinstance(line, str) for line in lines):
            return tuple(lines)
    raise ValueError("Invalid archived raw evidence")


def decode_poll(row: sqlite3.Row, protocol: Protocol) -> ArchivedPoll:
    raw = _decode_raw(row, protocol)
    quality = DataQuality(row["quality"])
    timestamp = datetime.fromisoformat(row["finished_utc"])
    record: TelemetryRecord
    if quality is DataQuality.GOOD:
        if raw is None:
            raise ValueError("Archived sample has no raw evidence")
        record = TelemetrySample(
            row["session_id"],
            row["sequence"],
            row["parameter_id"],
            protocol,
            timestamp,
            row["monotonic_ns"],
            row["latency_ns"],
            decode_number(row["value_integer"], row["value_real"]),
            row["unit"],
            raw,
        )
    else:
        record = TelemetryFailure(
            row["session_id"],
            row["sequence"],
            row["parameter_id"],
            protocol,
            timestamp,
            row["monotonic_ns"],
            row["latency_ns"],
            FailureKind(row["failure_kind"]),
            row["failure_reason"],
            raw,
        )
    if quality_of(record) is not quality:
        raise ValueError("Archived quality does not match the record")
    return ArchivedPoll(record, row["revision"], quality)
