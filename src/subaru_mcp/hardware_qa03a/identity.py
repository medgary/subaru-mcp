"""Informational identity summary; truncation is reported, not assumed away."""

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
    complete: bool
    digest: str

    def as_dict(self) -> dict[str, object]:
        return {
            "declared_length": self.declared_length,
            "received_bytes": self.received_bytes,
            "lines": self.lines,
            "buffer_full": self.buffer_full,
            "complete": self.complete,
            "sha256_16": self.digest,
        }


def summarize_identity(lines: Sequence[str]) -> IdentitySummary:
    """Count what arrived instead of trusting the declared length."""
    ordered = tuple(lines)
    declared: int | None = None
    received = 0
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
        received += len(_BYTE.findall(payload))
    if len(ordered) == 1 and ":" not in ordered[0]:
        # A single line is a complete answer on its own; the count is implicit.
        received = len(_BYTE.findall(ordered[0]))
        declared = received or None
    text = "\n".join(item.strip() for item in ordered)
    return IdentitySummary(
        declared_length=declared,
        received_bytes=received,
        lines=len(ordered),
        buffer_full=any(item.strip().upper() == "BUFFER FULL" for item in ordered),
        complete=declared is not None and declared == received,
        digest=hashlib.sha256(text.encode("ascii", "replace")).hexdigest()[:16],
    )
