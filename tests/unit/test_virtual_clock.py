import pytest

from subaru_mcp.simulator.clock import VirtualClock


def test_initial_time() -> None:
    assert VirtualClock().now == 0.0


def test_advance() -> None:
    clock = VirtualClock()
    clock.advance(1.25)
    clock.advance(2.5)
    clock.advance(0.0)
    assert clock.now == 3.75


@pytest.mark.parametrize(
    "seconds", [-1.0, float("nan"), float("inf"), -float("inf"), True]
)
def test_invalid_advance(seconds: float) -> None:
    clock = VirtualClock()
    clock.advance(2.0)
    with pytest.raises(ValueError):
        clock.advance(seconds)
    assert clock.now == 2.0


def test_overflow() -> None:
    clock = VirtualClock()
    clock.advance(1e308)
    with pytest.raises(ValueError):
        clock.advance(1e308)
    assert clock.now == 1e308


def test_reset_and_isolation() -> None:
    first = VirtualClock()
    second = VirtualClock()
    first.advance(5.0)
    assert second.now == 0.0
    first.reset()
    assert first.now == 0.0
