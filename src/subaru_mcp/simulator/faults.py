import math
from dataclasses import dataclass
from enum import StrEnum


class FaultKind(StrEnum):
    NORMAL = "normal"
    DELAY = "delay"
    FRAGMENTATION = "fragmentation"
    DISCONNECT = "disconnect"
    NO_RESPONSE = "no_response"
    CORRUPTION = "corruption"
    TRUNCATION = "truncation"


@dataclass(frozen=True)
class Fault:
    kind: FaultKind
    delay: float = 0.0
    size: int = 0


@dataclass(frozen=True)
class ScheduledFault:
    request_index: int
    fault: Fault


_NORMAL = Fault(FaultKind.NORMAL)

_PROFILES: dict[str, tuple[ScheduledFault, ...]] = {
    "unstable_connection": (
        ScheduledFault(3, Fault(FaultKind.DELAY, delay=0.1)),
        ScheduledFault(5, Fault(FaultKind.NO_RESPONSE)),
        ScheduledFault(7, Fault(FaultKind.CORRUPTION)),
        ScheduledFault(9, Fault(FaultKind.DISCONNECT)),
    ),
    "slow_ecu": tuple(
        ScheduledFault(index, Fault(FaultKind.DELAY, delay=delay))
        for index, delay in enumerate(
            (0.1, 0.25, 0.5, 1.0, 1.5, 2.5),
            start=1,
        )
    ),
}


def fault_profile_names() -> tuple[str, ...]:
    return tuple(_PROFILES)


def fault_profile(name: str) -> tuple[ScheduledFault, ...]:
    try:
        return _PROFILES[name]
    except KeyError:
        raise ValueError(f"Unknown fault profile: {name}") from None


def _finite_number(value: float) -> bool:
    if type(value) not in (int, float):
        return False

    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _validate_fault(fault: Fault) -> None:
    if not isinstance(fault, Fault):
        raise ValueError("Invalid fault definition")  # noqa: TRY004

    if not isinstance(fault.kind, FaultKind):
        raise ValueError("Invalid fault kind")  # noqa: TRY004

    if not _finite_number(fault.delay):
        raise ValueError("Delay must be a finite number")

    if type(fault.size) is not int:
        raise ValueError("Size must be an integer")

    if fault.kind is FaultKind.DELAY:
        if fault.delay <= 0:
            raise ValueError("Delay must be positive")
    elif fault.delay != 0.0:
        raise ValueError("Unexpected delay parameter")

    if fault.kind in (
        FaultKind.FRAGMENTATION,
        FaultKind.TRUNCATION,
    ):
        if fault.size <= 0:
            raise ValueError("Size must be positive")
    elif fault.size != 0:
        raise ValueError("Unexpected size parameter")


class FaultInjectionEngine:
    def __init__(
        self,
        schedule: tuple[ScheduledFault, ...] = (),
    ) -> None:
        validated: dict[int, Fault] = {}

        for item in schedule:
            if not isinstance(item, ScheduledFault):
                raise ValueError("Invalid scheduled fault")  # noqa: TRY004

            index = item.request_index

            if type(index) is not int or index <= 0:
                raise ValueError("Request index must be a positive integer")

            if index in validated:
                raise ValueError(f"Duplicate request index: {index}")

            _validate_fault(item.fault)
            validated[index] = item.fault

        self._schedule = validated
        self._request_count = 0

    @property
    def request_count(self) -> int:
        return self._request_count

    def next_fault(self) -> Fault:
        self._request_count += 1
        return self._schedule.get(
            self._request_count,
            _NORMAL,
        )

    def reset(self) -> None:
        self._request_count = 0
