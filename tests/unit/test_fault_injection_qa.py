from dataclasses import FrozenInstanceError

import pytest

from subaru_mcp.simulator.faults import (
    Fault,
    FaultInjectionEngine,
    FaultKind,
    ScheduledFault,
    fault_profile,
    fault_profile_names,
)


def test_fault_is_immutable() -> None:
    fault = Fault(FaultKind.DELAY, delay=0.1)

    with pytest.raises(FrozenInstanceError):
        fault.delay = 1.0  # type: ignore[misc]


def test_scheduled_fault_is_immutable() -> None:
    scheduled = ScheduledFault(
        1,
        Fault(FaultKind.DISCONNECT),
    )

    with pytest.raises(FrozenInstanceError):
        scheduled.request_index = 2  # type: ignore[misc]


def test_unsorted_schedule() -> None:
    first = Fault(FaultKind.DISCONNECT)
    second = Fault(FaultKind.CORRUPTION)

    engine = FaultInjectionEngine(
        (
            ScheduledFault(4, second),
            ScheduledFault(2, first),
        )
    )

    assert engine.next_fault() == Fault(FaultKind.NORMAL)
    assert engine.next_fault() == first
    assert engine.next_fault() == Fault(FaultKind.NORMAL)
    assert engine.next_fault() == second


def test_large_request_index() -> None:
    engine = FaultInjectionEngine(
        (
            ScheduledFault(
                10**12,
                Fault(FaultKind.DISCONNECT),
            ),
        )
    )

    assert engine.next_fault() == Fault(FaultKind.NORMAL)
    assert engine.request_count == 1


def test_consecutive_faults() -> None:
    faults = (
        Fault(FaultKind.DISCONNECT),
        Fault(FaultKind.NO_RESPONSE),
        Fault(FaultKind.CORRUPTION),
    )

    engine = FaultInjectionEngine(
        tuple(
            ScheduledFault(index, fault) for index, fault in enumerate(faults, start=1)
        )
    )

    assert tuple(engine.next_fault() for _ in range(3)) == faults


def test_explicit_normal_fault() -> None:
    engine = FaultInjectionEngine((ScheduledFault(1, Fault(FaultKind.NORMAL)),))

    assert engine.next_fault() == Fault(FaultKind.NORMAL)
    assert engine.request_count == 1


def test_reset_before_first_request() -> None:
    engine = FaultInjectionEngine()

    engine.reset()
    engine.reset()

    assert engine.request_count == 0
    assert engine.next_fault() == Fault(FaultKind.NORMAL)


def test_reset_does_not_affect_other_engine() -> None:
    schedule = fault_profile("unstable_connection")

    first = FaultInjectionEngine(schedule)
    second = FaultInjectionEngine(schedule)

    first.next_fault()
    second.next_fault()
    second.next_fault()

    first.reset()

    assert first.request_count == 0
    assert second.request_count == 2

    assert second.next_fault() == Fault(
        FaultKind.DELAY,
        delay=0.1,
    )


@pytest.mark.parametrize("name", fault_profile_names())
def test_profile_reproducibility(name: str) -> None:
    engine = FaultInjectionEngine(fault_profile(name))

    expected = tuple(engine.next_fault() for _ in range(20))

    for _ in range(3):
        engine.reset()

        assert tuple(engine.next_fault() for _ in range(20)) == expected


@pytest.mark.parametrize("name", fault_profile_names())
def test_profile_does_not_repeat(name: str) -> None:
    engine = FaultInjectionEngine(fault_profile(name))

    for _ in range(20):
        engine.next_fault()

    for _ in range(100):
        assert engine.next_fault() == Fault(FaultKind.NORMAL)

    assert engine.request_count == 120


@pytest.mark.parametrize("delay", [True, False])
def test_boolean_delay_rejected(delay: bool) -> None:
    with pytest.raises(ValueError):
        FaultInjectionEngine(
            (
                ScheduledFault(
                    1,
                    Fault(FaultKind.DELAY, delay=delay),
                ),
            )
        )


def test_overflowing_delay_rejected() -> None:
    with pytest.raises(ValueError):
        FaultInjectionEngine(
            (
                ScheduledFault(
                    1,
                    Fault(FaultKind.DELAY, delay=10**1000),
                ),
            )
        )


def test_small_positive_delay() -> None:
    fault = Fault(FaultKind.DELAY, delay=1e-300)

    engine = FaultInjectionEngine((ScheduledFault(1, fault),))

    assert engine.next_fault() == fault


def test_invalid_fault_kind() -> None:
    fault = Fault("unknown")  # type: ignore[arg-type]

    with pytest.raises(ValueError):
        FaultInjectionEngine((ScheduledFault(1, fault),))


def test_invalid_fault_object() -> None:
    scheduled = ScheduledFault(
        1,
        None,  # type: ignore[arg-type]
    )

    with pytest.raises(ValueError):
        FaultInjectionEngine((scheduled,))


def test_invalid_scheduled_fault_object() -> None:
    with pytest.raises(ValueError):
        FaultInjectionEngine(
            (None,),  # type: ignore[arg-type]
        )


@pytest.mark.parametrize(
    "kind",
    [
        FaultKind.FRAGMENTATION,
        FaultKind.TRUNCATION,
    ],
)
def test_minimum_valid_size(kind: FaultKind) -> None:
    fault = Fault(kind, size=1)

    engine = FaultInjectionEngine((ScheduledFault(1, fault),))

    assert engine.next_fault() == fault


def test_unused_boolean_size_rejected() -> None:
    with pytest.raises(ValueError):
        FaultInjectionEngine(
            (
                ScheduledFault(
                    1,
                    Fault(FaultKind.NORMAL, size=False),
                ),
            )
        )


def test_unused_boolean_delay_rejected() -> None:
    with pytest.raises(ValueError):
        FaultInjectionEngine(
            (
                ScheduledFault(
                    1,
                    Fault(FaultKind.NORMAL, delay=False),
                ),
            )
        )


def test_profile_definitions_are_immutable() -> None:
    profile = fault_profile("unstable_connection")

    assert isinstance(profile, tuple)

    with pytest.raises(FrozenInstanceError):
        profile[0].request_index = 99  # type: ignore[misc]

    assert fault_profile("unstable_connection")[0].request_index == 3
