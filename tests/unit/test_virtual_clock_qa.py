import pytest

from subaru_mcp.simulator.clock import VirtualClock


def test_zero_and_fractional_steps() -> None:
    clock = VirtualClock()
    clock.advance(0)
    for _ in range(8):
        clock.advance(0.125)
    assert clock.now == 1.0
    clock.advance(0.0)
    assert clock.now == 1.0


@pytest.mark.parametrize("seconds", ["1", None, 10**400, False])
def test_invalid_step_is_atomic(seconds: float) -> None:
    clock = VirtualClock()
    clock.advance(3.0)
    with pytest.raises(ValueError):
        clock.advance(seconds)
    assert clock.now == 3.0


def test_overflow_recovery() -> None:
    clock = VirtualClock()
    clock.advance(1e308)
    with pytest.raises(ValueError):
        clock.advance(1e308)
    assert clock.now == 1e308
    clock.reset()
    clock.advance(2.0)
    assert clock.now == 2.0
