import math
from dataclasses import FrozenInstanceError, replace
from typing import cast

import pytest

from subaru_mcp.simulator.clock import VirtualClock
from subaru_mcp.simulator.scenario import EngineState, ScenarioEngine, ScenarioEvent

IDLE = EngineState(800, 65.0, 15.0, (0, 0, 0, 0))
LOAD = EngineState(3000, 90.0, 75.0, (0, 0, 0, 8))


def test_exact_boundary() -> None:
    clock = VirtualClock()
    engine = ScenarioEngine(
        scenario=(ScenarioEvent(0.0, IDLE), ScenarioEvent(1.0, LOAD)), clock=clock
    )
    before = math.nextafter(1.0, 0.0)
    clock.advance(before)
    assert engine.snapshot().state == IDLE
    clock.advance(1.0 - before)
    assert engine.snapshot().state == LOAD
    clock.advance(1000)
    assert engine.snapshot().elapsed == 1001.0
    assert engine.snapshot().state == LOAD


@pytest.mark.parametrize(
    "state",
    [
        EngineState(0, -40, 0, (0, 0, 0, 0)),
        EngineState(16383, 215, 100, (255, 255, 255, 255)),
    ],
)
def test_state_boundaries(state: EngineState) -> None:
    engine = ScenarioEngine(scenario=(ScenarioEvent(0, state),), clock=VirtualClock())
    assert engine.snapshot().state == state


@pytest.mark.parametrize(
    "state",
    [
        replace(IDLE, rpm=16384),
        replace(IDLE, coolant_c=216),
        replace(IDLE, coolant_c=True),
        replace(IDLE, load_pct=float("inf")),
        replace(IDLE, load_pct=True),
        replace(IDLE, roughness=(0, 0, 0, True)),
        replace(IDLE, roughness=cast("tuple[int, int, int, int]", (0, 0, 0))),
        replace(IDLE, roughness=cast("tuple[int, int, int, int]", [0, 0, 0, 0])),
    ],
)
def test_invalid_state(state: EngineState) -> None:
    with pytest.raises(ValueError):
        ScenarioEngine(scenario=(ScenarioEvent(0, state),), clock=VirtualClock())


def test_wrong_state_type() -> None:
    with pytest.raises(TypeError):
        ScenarioEngine(
            scenario=(ScenarioEvent(0, cast("EngineState", None)),),
            clock=VirtualClock(),
        )


def test_frozen_records() -> None:
    event = ScenarioEvent(0, IDLE)
    snapshot = ScenarioEngine(scenario=(event,), clock=VirtualClock()).snapshot()
    with pytest.raises(FrozenInstanceError):
        event.at = 1
    with pytest.raises(FrozenInstanceError):
        snapshot.elapsed = 1
    with pytest.raises(FrozenInstanceError):
        snapshot.state.rpm = 1


def test_long_replay_and_isolation() -> None:
    timeline = tuple(ScenarioEvent(float(i), replace(IDLE, rpm=i)) for i in range(1000))
    first_clock = VirtualClock()
    second_clock = VirtualClock()
    first = ScenarioEngine(scenario=timeline, clock=first_clock)
    second = ScenarioEngine(scenario=timeline, clock=second_clock)
    for _ in range(3):
        for step in (0, 1, 499, 499, 100):
            first_clock.advance(step)
            assert first.snapshot().state.rpm == min(int(first_clock.now), 999)
        assert second.snapshot().state.rpm == 0
        first.reset()
        assert first.snapshot() == second.snapshot()
