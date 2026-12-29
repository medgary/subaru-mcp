"""Monotonic and wall-clock seam for Hardware QA-02."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from time import perf_counter
from typing import Protocol


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


class Clock(Protocol):
    def monotonic(self) -> float: ...

    def utc_now(self) -> str: ...

    async def sleep(self, seconds: float) -> None: ...


class RealClock:
    """Default clock backed by the system monotonic clock and asyncio."""

    def monotonic(self) -> float:
        return perf_counter()

    def utc_now(self) -> str:
        return utc_now()

    async def sleep(self, seconds: float) -> None:
        if seconds > 0:
            await asyncio.sleep(seconds)
