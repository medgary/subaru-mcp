"""Deterministic priority selection with configurable aging thresholds."""

from dataclasses import dataclass

from subaru_mcp.registry.model import Priority
from subaru_mcp.scheduler.model import PollingTask
from subaru_mcp.scheduler.selection import select_next


@dataclass(frozen=True)
class AgingPolicy:
    critical_ns: int = 250_000_000
    high_ns: int = 500_000_000
    normal_ns: int = 1_000_000_000
    low_ns: int = 2_000_000_000

    def __post_init__(self) -> None:
        for threshold in (self.critical_ns, self.high_ns, self.normal_ns, self.low_ns):
            if type(threshold) is not int or threshold < 0:
                raise ValueError("Invalid aging threshold")


def select_next_fair(
    tasks: tuple[PollingTask, ...],
    *,
    now_ns: int,
    policy: AgingPolicy = AgingPolicy(),
) -> PollingTask | None:
    """Prefer excessively overdue tasks, otherwise preserve strict priority."""
    if not isinstance(policy, AgingPolicy):
        raise ValueError("Invalid aging policy")  # noqa: TRY004
    strict = select_next(tasks, now_ns=now_ns)
    if strict is None:
        return None
    thresholds = {
        Priority.CRITICAL: (policy.critical_ns, 0),
        Priority.HIGH: (policy.high_ns, 1),
        Priority.NORMAL: (policy.normal_ns, 2),
        Priority.LOW: (policy.low_ns, 3),
    }
    selected = strict
    best_key: tuple[int, int] | None = None
    for task in tasks:
        threshold, rank = thresholds[task.parameter.definition.priority]
        if now_ns - task.next_due_ns >= threshold:
            key = (task.next_due_ns, rank)
            if best_key is None or key < best_key:
                selected = task
                best_key = key
    return selected
