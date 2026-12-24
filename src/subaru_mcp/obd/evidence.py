"""Immutable OBD-II PID bitmap evidence."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ObdCapabilityEvidence:
    """Bitmap payloads from one discovery session and responder."""

    first: bytes | None = None
    second: bytes | None = None

    def __post_init__(self) -> None:
        for name, bitmap in (("first", self.first), ("second", self.second)):
            if bitmap is not None and (type(bitmap) is not bytes or len(bitmap) != 4):
                raise ValueError(f"{name} bitmap must be exactly four bytes or None")
        if self.second is not None and (self.first is None or not self.first[3] & 1):
            raise ValueError("Second bitmap requires PID 0x20 continuation")
