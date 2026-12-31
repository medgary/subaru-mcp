"""Informational identity summary; truncation and padding are both reported."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass

_HEX3 = re.compile(r"[0-9A-Fa-f]{3}")
_BYTE = re.compile(r"[0-9A-Fa-f]{2}")


@dataclass(frozen=True)
class IdentitySummary:
    declared_length: int | None
    received_bytes: int
    lines: int
    buffer_full: bool
    padded: bool
    complete: bool
    digest: str

    def as_dict(self) -> dict[str, object]:
        return {
            "declared_length": self.declared_length,
            "received_bytes": self.received_bytes,
            "lines": self.lines,
            "buffer_full": self.buffer_full,
            "padded": self.padded,
            "complete": self.complete,
            "sha256_16": self.digest,
        }


def _chunks(ordered: Sequence[str]) -> tuple[int | None, list[list[str]]]:
    declared: int | None = None
    payloads: list[list[str]] = []
    expected_index = 0
    for position, line in enumerate(ordered):
        text = line.strip()
        if position == 0 and len(ordered) > 1 and _HEX3.fullmatch(text):
            declared = int(text, 16)
            continue
        label, separator, payload = text.partition(":")
        if not separator or label.strip().upper() != f"{expected_index:X}":
            continue
        expected_index += 1
        payloads.append(_BYTE.findall(payload))
    return declared, payloads


def summarize_identity(lines: Sequence[str]) -> IdentitySummary:
    """Count what arrived, allowing the trailing zero padding some adapters add."""
    ordered = tuple(line.strip() for line in lines)
    declared, payloads = _chunks(ordered)
    if declared is None and len(ordered) == 1 and ":" not in ordered[0]:
        # A single line is a complete answer on its own; the count is implicit.
        received = len(_BYTE.findall(ordered[0]))
        declared = received or None
        complete = declared is not None
        padded = False
    else:
        remaining = declared
        received = 0
        padded = False
        non_zero_padding = False
        for pairs in payloads:
            if remaining is None:
                received += len(pairs)
                continue
            take = max(0, min(len(pairs), remaining))
            extra = pairs[take:]
            if extra:
                padded = True
                if any(pair.upper() != "00" for pair in extra):
                    non_zero_padding = True
            received += take
            remaining -= take
        complete = (
            declared is not None and received == declared and not non_zero_padding
        )
    return IdentitySummary(
        declared_length=declared,
        received_bytes=received,
        lines=len(ordered),
        buffer_full=any(line.upper() == "BUFFER FULL" for line in ordered),
        padded=padded,
        complete=complete,
        digest=hashlib.sha256(
            "\n".join(ordered).encode("ascii", "replace")
        ).hexdigest()[:16],
    )
