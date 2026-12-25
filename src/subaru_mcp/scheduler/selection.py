"""Deterministic, read-only priority selection."""

from subaru_mcp.registry.model import Priority, Protocol
from subaru_mcp.scheduler.model import PollingTask

_PRIORITY_RANK = {
    Priority.CRITICAL: 0,
    Priority.HIGH: 1,
    Priority.NORMAL: 2,
    Priority.LOW: 3,
}


def select_next(tasks: tuple[PollingTask, ...], *, now_ns: int) -> PollingTask | None:
    """Return the highest-ranked due task without modifying the schedule."""
    if type(now_ns) is not int or now_ns < 0:
        raise ValueError("Invalid current time")
    if type(tasks) is not tuple:
        raise ValueError("Schedule must be a tuple")

    seen: set[str] = set()
    protocol: Protocol | None = None
    selected: PollingTask | None = None
    best_key: tuple[int, int] | None = None
    for task in tasks:
        if not isinstance(task, PollingTask):
            raise ValueError("Invalid polling task")  # noqa: TRY004
        definition = task.parameter.definition
        if definition.id in seen:
            raise ValueError("Duplicate parameter ID")
        seen.add(definition.id)
        if protocol is None:
            protocol = definition.protocol
        elif definition.protocol is not protocol:
            raise ValueError("Mixed diagnostic protocols")
        if protocol is Protocol.SSM and definition.byte_length != 1:
            raise ValueError("Multibyte SSM polling is not supported")
        if task.next_due_ns <= now_ns:
            key = (_PRIORITY_RANK[definition.priority], task.next_due_ns)
            if best_key is None or key < best_key:
                selected = task
                best_key = key
    return selected
