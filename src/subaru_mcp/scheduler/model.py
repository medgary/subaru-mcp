"""Immutable polling schedule model."""

from dataclasses import dataclass
from math import isfinite

from subaru_mcp.registry.capability import CapabilityStatus, ResolvedParameter
from subaru_mcp.registry.model import Protocol
from subaru_mcp.registry.resolved_catalog import ResolvedParameterCatalog


def period_ns(target_hz: float) -> int:
    if type(target_hz) not in (int, float) or not 0 < target_hz <= 1_000_000_000:
        raise ValueError("Invalid target frequency")
    if not isfinite(target_hz):
        raise ValueError("Invalid target frequency")
    numerator, denominator = target_hz.as_integer_ratio()
    return (1_000_000_000 * denominator + numerator - 1) // numerator


@dataclass(frozen=True)
class PollingTask:
    parameter: ResolvedParameter
    interval_ns: int
    next_due_ns: int

    def __post_init__(self) -> None:
        if not isinstance(self.parameter, ResolvedParameter):
            raise ValueError("Invalid resolved parameter")  # noqa: TRY004
        if self.parameter.status is not CapabilityStatus.SUPPORTED:
            raise ValueError("Parameter is not supported")
        if type(self.interval_ns) is not int or self.interval_ns <= 0:
            raise ValueError("Invalid interval")
        if self.interval_ns != period_ns(self.parameter.definition.target_hz):
            raise ValueError("Interval does not match target frequency")
        if type(self.next_due_ns) is not int or self.next_due_ns < 0:
            raise ValueError("Invalid due time")


def build_schedule(
    catalog: ResolvedParameterCatalog, *, protocol: Protocol, start_ns: int
) -> tuple[PollingTask, ...]:
    if not isinstance(catalog, ResolvedParameterCatalog):
        raise ValueError("Invalid catalog")  # noqa: TRY004
    if not isinstance(protocol, Protocol):
        raise ValueError("Invalid protocol")  # noqa: TRY004
    if type(start_ns) is not int or start_ns < 0:
        raise ValueError("Invalid start time")
    tasks = []
    for parameter in catalog.supported():
        definition = parameter.definition
        if definition.protocol is not protocol:
            continue
        if protocol is Protocol.SSM and definition.byte_length != 1:
            raise ValueError("Multibyte SSM polling is not supported")
        tasks.append(PollingTask(parameter, period_ns(definition.target_hz), start_ns))
    return tuple(tasks)
