"""Immutable dynamic polling configuration."""

import re
from dataclasses import dataclass, replace

from subaru_mcp.registry.capability import CapabilityStatus, ResolvedParameter
from subaru_mcp.registry.model import Priority, Protocol
from subaru_mcp.registry.resolved_catalog import ResolvedParameterCatalog
from subaru_mcp.scheduler.model import PollingTask, period_ns
from subaru_mcp.scheduler.selection import select_next


@dataclass(frozen=True)
class PollingOverride:
    parameter_id: str
    enabled: bool | None = None
    target_hz: float | None = None
    priority: Priority | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.parameter_id, str) or not re.fullmatch(
            r"[a-z][a-z0-9_]*", self.parameter_id
        ):
            raise ValueError("Invalid parameter ID")
        if self.enabled is not None and type(self.enabled) is not bool:
            raise ValueError("Invalid enabled flag")
        if self.target_hz is not None:
            period_ns(self.target_hz)
        if self.priority is not None and not isinstance(self.priority, Priority):
            raise ValueError("Invalid priority")


def _lookup(
    catalog: ResolvedParameterCatalog, parameter_id: str, protocol: Protocol
) -> ResolvedParameter:
    try:
        parameter = catalog.get(parameter_id)
    except KeyError as exc:
        raise ValueError("Unknown parameter ID") from exc
    definition = parameter.definition
    if (
        parameter.status is not CapabilityStatus.SUPPORTED
        or definition.protocol is not protocol
    ):
        raise ValueError("Parameter unavailable for this schedule")
    if protocol is Protocol.SSM and definition.byte_length != 1:
        raise ValueError("Multibyte SSM polling is not supported")
    return parameter


def _apply(
    parameter: ResolvedParameter,
    task: PollingTask | None,
    override: PollingOverride,
    now_ns: int,
) -> PollingTask | None:
    if override.enabled is False:
        if override.target_hz is not None or override.priority is not None:
            raise ValueError("Disabled override cannot change frequency or priority")
        return None
    if task is None and override.enabled is not True:
        if override.target_hz is not None or override.priority is not None:
            raise ValueError("Absent parameter must be enabled explicitly")
        return None
    current = task.parameter if task is not None else parameter
    definition = current.definition
    hz = definition.target_hz if override.target_hz is None else override.target_hz
    priority = definition.priority if override.priority is None else override.priority
    updated = replace(definition, target_hz=hz, priority=priority)
    if task is not None and updated == definition:
        return task
    interval = period_ns(hz)
    due = now_ns
    if task is not None:
        due = now_ns + interval if hz != definition.target_hz else task.next_due_ns
    return PollingTask(replace(current, definition=updated), interval, due)


def reconfigure_schedule(
    tasks: tuple[PollingTask, ...],
    catalog: ResolvedParameterCatalog,
    overrides: tuple[PollingOverride, ...],
    *,
    protocol: Protocol,
    now_ns: int,
) -> tuple[PollingTask, ...]:
    """Apply overrides atomically, retaining existing task order."""
    if not isinstance(catalog, ResolvedParameterCatalog):
        raise ValueError("Invalid catalog")  # noqa: TRY004
    if not isinstance(protocol, Protocol):
        raise ValueError("Invalid protocol")  # noqa: TRY004
    if type(overrides) is not tuple:
        raise ValueError("Overrides must be a tuple")
    select_next(tasks, now_ns=now_ns)
    active: dict[str, PollingTask] = {}
    for task in tasks:
        definition = task.parameter.definition
        base = _lookup(catalog, definition.id, protocol)
        normalized = replace(
            definition,
            target_hz=base.definition.target_hz,
            priority=base.definition.priority,
        )
        if replace(task.parameter, definition=normalized) != base:
            raise ValueError("Stale task metadata")
        active[definition.id] = task
    seen: set[str] = set()
    added: dict[str, PollingTask] = {}
    for override in overrides:
        if not isinstance(override, PollingOverride):
            raise ValueError("Invalid override")  # noqa: TRY004
        parameter_id = override.parameter_id
        if parameter_id in seen:
            raise ValueError("Duplicate override")
        seen.add(parameter_id)
        base = _lookup(catalog, parameter_id, protocol)
        task_or_none = active.get(parameter_id)
        updated = _apply(base, task_or_none, override, now_ns)
        if updated is None:
            active.pop(parameter_id, None)
        elif task_or_none is not None:
            active[parameter_id] = updated
        else:
            added[parameter_id] = updated
    return (
        *active.values(),
        *(
            added[p.definition.id]
            for p in catalog.parameters()
            if p.definition.id in added
        ),
    )
