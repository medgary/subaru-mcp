import pytest

from subaru_mcp.simulator.faults import (
    Fault,
    FaultInjectionEngine,
    FaultKind,
    ScheduledFault,
    fault_profile,
    fault_profile_names,
)


def test_empty_schedule() -> None:
    engine = FaultInjectionEngine()

    assert engine.request_count == 0
    assert engine.next_fault() == Fault(FaultKind.NORMAL)
    assert engine.request_count == 1


@pytest.mark.parametrize(
    "fault",
    [
        Fault(FaultKind.DELAY, delay=0.1),
        Fault(FaultKind.FRAGMENTATION, size=2),
        Fault(FaultKind.DISCONNECT),
        Fault(FaultKind.NO_RESPONSE),
        Fault(FaultKind.CORRUPTION),
        Fault(FaultKind.TRUNCATION, size=3),
    ],
)
def test_scheduled_fault(fault: Fault) -> None:
    engine = FaultInjectionEngine((ScheduledFault(2, fault),))

    assert engine.next_fault() == Fault(FaultKind.NORMAL)
    assert engine.next_fault() == fault
    assert engine.next_fault() == Fault(FaultKind.NORMAL)
    assert engine.request_count == 3


def test_multiple_faults() -> None:
    delay = Fault(FaultKind.DELAY, delay=0.1)
    disconnect = Fault(FaultKind.DISCONNECT)

    engine = FaultInjectionEngine(
        (
            ScheduledFault(2, delay),
            ScheduledFault(4, disconnect),
        )
    )

    assert engine.next_fault() == Fault(FaultKind.NORMAL)
    assert engine.next_fault() == delay
    assert engine.next_fault() == Fault(FaultKind.NORMAL)
    assert engine.next_fault() == disconnect
    assert engine.next_fault() == Fault(FaultKind.NORMAL)


def test_reset() -> None:
    fault = Fault(FaultKind.DISCONNECT)
    engine = FaultInjectionEngine((ScheduledFault(2, fault),))

    first = tuple(engine.next_fault() for _ in range(5))

    engine.reset()

    assert engine.request_count == 0

    second = tuple(engine.next_fault() for _ in range(5))

    assert first == second
    assert engine.request_count == 5


def test_isolation() -> None:
    schedule = (ScheduledFault(2, Fault(FaultKind.DISCONNECT)),)

    first = FaultInjectionEngine(schedule)
    second = FaultInjectionEngine(schedule)

    first.next_fault()
    first.next_fault()

    assert first.request_count == 2
    assert second.request_count == 0

    assert second.next_fault() == Fault(FaultKind.NORMAL)


@pytest.mark.parametrize("index", [0, -1, True])
def test_invalid_request_index(index: int) -> None:
    with pytest.raises(ValueError):
        FaultInjectionEngine(
            (
                ScheduledFault(
                    index,
                    Fault(FaultKind.DISCONNECT),
                ),
            )
        )


def test_duplicate_request_index() -> None:
    with pytest.raises(ValueError):
        FaultInjectionEngine(
            (
                ScheduledFault(
                    1,
                    Fault(FaultKind.DISCONNECT),
                ),
                ScheduledFault(
                    1,
                    Fault(FaultKind.NO_RESPONSE),
                ),
            )
        )


@pytest.mark.parametrize(
    "delay",
    [
        0.0,
        -1.0,
        float("nan"),
        float("inf"),
        float("-inf"),
    ],
)
def test_invalid_delay(delay: float) -> None:
    with pytest.raises(ValueError):
        FaultInjectionEngine(
            (
                ScheduledFault(
                    1,
                    Fault(FaultKind.DELAY, delay=delay),
                ),
            )
        )


@pytest.mark.parametrize(
    "kind",
    [
        FaultKind.FRAGMENTATION,
        FaultKind.TRUNCATION,
    ],
)
@pytest.mark.parametrize("size", [0, -1, True])
def test_invalid_size(kind: FaultKind, size: int) -> None:
    with pytest.raises(ValueError):
        FaultInjectionEngine(
            (
                ScheduledFault(
                    1,
                    Fault(kind, size=size),
                ),
            )
        )


def test_unused_delay() -> None:
    with pytest.raises(ValueError):
        FaultInjectionEngine(
            (
                ScheduledFault(
                    1,
                    Fault(FaultKind.DISCONNECT, delay=1.0),
                ),
            )
        )


def test_unused_size() -> None:
    with pytest.raises(ValueError):
        FaultInjectionEngine(
            (
                ScheduledFault(
                    1,
                    Fault(FaultKind.DELAY, delay=0.1, size=2),
                ),
            )
        )


def test_profile_catalog() -> None:
    assert fault_profile_names() == (
        "unstable_connection",
        "slow_ecu",
    )


def test_unknown_profile() -> None:
    with pytest.raises(ValueError):
        fault_profile("unknown")


def test_unstable_connection_profile() -> None:
    engine = FaultInjectionEngine(fault_profile("unstable_connection"))

    actual = tuple(engine.next_fault() for _ in range(10))

    assert actual == (
        Fault(FaultKind.NORMAL),
        Fault(FaultKind.NORMAL),
        Fault(FaultKind.DELAY, delay=0.1),
        Fault(FaultKind.NORMAL),
        Fault(FaultKind.NO_RESPONSE),
        Fault(FaultKind.NORMAL),
        Fault(FaultKind.CORRUPTION),
        Fault(FaultKind.NORMAL),
        Fault(FaultKind.DISCONNECT),
        Fault(FaultKind.NORMAL),
    )


def test_slow_ecu_profile() -> None:
    engine = FaultInjectionEngine(fault_profile("slow_ecu"))

    for delay in (0.1, 0.25, 0.5, 1.0, 1.5, 2.5):
        assert engine.next_fault() == Fault(
            FaultKind.DELAY,
            delay=delay,
        )

    assert engine.next_fault() == Fault(FaultKind.NORMAL)
