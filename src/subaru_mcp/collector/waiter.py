"""Interruptible collection waiting."""

import asyncio
from typing import Protocol

from subaru_mcp.telemetry.clock import Clock


class CollectionWaiter(Protocol):
    async def wait(
        self, *, deadline_ns: int | None, clock: Clock, wake_event: asyncio.Event
    ) -> None: ...


class AsyncioCollectionWaiter:
    async def wait(
        self, *, deadline_ns: int | None, clock: Clock, wake_event: asyncio.Event
    ) -> None:
        if deadline_ns is not None and (
            type(deadline_ns) is not int or deadline_ns < 0
        ):
            raise ValueError("Invalid deadline")
        if not callable(getattr(clock, "utc_now", None)) or not callable(
            getattr(clock, "monotonic_ns", None)
        ):
            raise ValueError("Invalid clock")  # noqa: TRY004
        if not isinstance(wake_event, asyncio.Event):
            raise ValueError("Invalid wake event")  # noqa: TRY004
        if wake_event.is_set():
            return
        if deadline_ns is None:
            await wake_event.wait()
            return
        now_ns = clock.monotonic_ns()
        if type(now_ns) is not int or now_ns < 0:
            raise ValueError("Invalid current time")
        if deadline_ns <= now_ns:
            return
        # Bound individual waits to avoid float overflow for distant deadlines.
        delay = min(deadline_ns - now_ns, 86_400_000_000_000) / 1_000_000_000
        try:
            async with asyncio.timeout(delay):
                await wake_event.wait()
        except TimeoutError:
            pass
