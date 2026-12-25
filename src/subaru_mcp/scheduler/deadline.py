"""Fixed-rate deadline management using monotonic nanoseconds."""

from subaru_mcp.registry.model import Protocol
from subaru_mcp.scheduler.model import PollingTask
from subaru_mcp.scheduler.selection import select_next


def advance_deadline(task: PollingTask, *, completed_ns: int) -> PollingTask:
    """Advance to the first scheduled slot strictly after completion."""
    if not isinstance(task, PollingTask):
        raise ValueError("Invalid polling task")  # noqa: TRY004
    definition = task.parameter.definition
    if definition.protocol is Protocol.SSM and definition.byte_length != 1:
        raise ValueError("Multibyte SSM polling is not supported")
    if type(completed_ns) is not int or completed_ns < task.next_due_ns:
        raise ValueError("Invalid completion time")
    periods = (completed_ns - task.next_due_ns) // task.interval_ns + 1
    return PollingTask(
        task.parameter, task.interval_ns, task.next_due_ns + periods * task.interval_ns
    )


def next_wakeup_ns(tasks: tuple[PollingTask, ...], *, now_ns: int) -> int | None:
    """Return the earliest actionable absolute time, or None if empty."""
    # Reuse selection's complete schedule validation, even for future tasks.
    if select_next(tasks, now_ns=now_ns) is not None:
        return now_ns
    return min((task.next_due_ns for task in tasks), default=None)
