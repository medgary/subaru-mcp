from dataclasses import FrozenInstanceError, replace

import pytest

from subaru_mcp.simulator.clock import VirtualClock
from subaru_mcp.simulator.scenario import EngineState, ScenarioEngine, ScenarioEvent

IDLE = EngineState(800, 65.0, 15.0, (0, 0, 0, 0))
LOAD = EngineState(3000, 90.0, 75.0, (0, 0, 0, 8))
TIMELINE = (ScenarioEvent(0.0, IDLE), ScenarioEvent(10.0, LOAD))


def test_timeline() -> None:
    clock = VirtualClock()
    engine = ScenarioEngine(scenario=TIMELINE, clock=clock)
    assert engine.snapshot().state == IDLE
    clock.advance(9.5)
    assert engine.snapshot().state == IDLE
    clock.advance(0.5)
    assert engine.snapshot().state == LOAD
    clock.advance(100.0)
    assert engine.snapshot().state == LOAD
    assert engine.snapshot().elapsed == 110.0


def test_reset_and_replay() -> None:
    clock = VirtualClock()
    engine = ScenarioEngine(scenario=TIMELINE, clock=clock)
    clock.advance(10.0)
    expected = engine.snapshot()
    engine.reset()
    assert clock.now == 0.0
    assert engine.snapshot().state == IDLE
    clock.advance(10.0)
    assert engine.snapshot() == expected


def test_snapshot_isolation() -> None:
    clock = VirtualClock()
    engine = ScenarioEngine(scenario=TIMELINE, clock=clock)
    other = ScenarioEngine(scenario=TIMELINE, clock=VirtualClock())
    snapshot = engine.snapshot()
    clock.advance(10.0)
    assert snapshot.state == IDLE
    assert other.snapshot() == snapshot
    with pytest.raises(FrozenInstanceError):
        snapshot.elapsed = 3.0  # type: ignore[misc]


@pytest.mark.parametrize(
    "events",
    [
        (),
        (ScenarioEvent(1.0, IDLE),),
        (ScenarioEvent(0.0, IDLE), ScenarioEvent(0.0, LOAD)),
        (ScenarioEvent(0.0, IDLE), ScenarioEvent(-1.0, LOAD)),
        (ScenarioEvent(0.0, IDLE), ScenarioEvent(float("nan"), LOAD)),
        (ScenarioEvent(0.0, IDLE), ScenarioEvent(float("inf"), LOAD)),
    ],
)
def test_invalid_timeline(events: tuple[ScenarioEvent, ...]) -> None:
    with pytest.raises(ValueError):
        ScenarioEngine(scenario=events, clock=VirtualClock())


@pytest.mark.parametrize(
    "state",
    [
        replace(IDLE, rpm=-1),
        replace(IDLE, rpm=True),
        replace(IDLE, coolant_c=float("nan")),
        replace(IDLE, coolant_c=-41.0),
        replace(IDLE, load_pct=101.0),
        replace(IDLE, load_pct=-1.0),
        replace(IDLE, roughness=(0, 0, 0, 256)),
        replace(IDLE, roughness=(0, 0, 0, -1)),
    ],
)
def test_invalid_state(state: EngineState) -> None:
    with pytest.raises(ValueError):
        ScenarioEngine(scenario=(ScenarioEvent(0.0, state),), clock=VirtualClock())
