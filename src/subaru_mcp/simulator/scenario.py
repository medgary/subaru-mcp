from bisect import bisect_right
from dataclasses import dataclass

from subaru_mcp.simulator.clock import VirtualClock, finite_number


@dataclass(frozen=True)
class EngineState:
    rpm: int
    coolant_c: float
    load_pct: float
    roughness: tuple[int, int, int, int]


@dataclass(frozen=True)
class ScenarioEvent:
    at: float
    state: EngineState


@dataclass(frozen=True)
class ScenarioSnapshot:
    elapsed: float
    state: EngineState


def _validate_state(state: EngineState) -> None:
    if not isinstance(state, EngineState):
        raise TypeError("Invalid engine state")
    if type(state.rpm) is not int or not 0 <= state.rpm <= 16383:
        raise ValueError("Invalid RPM")
    if not finite_number(state.coolant_c) or not -40 <= state.coolant_c <= 215:
        raise ValueError("Invalid coolant temperature")
    if not finite_number(state.load_pct) or not 0 <= state.load_pct <= 100:
        raise ValueError("Invalid engine load")
    if not isinstance(state.roughness, tuple) or len(state.roughness) != 4:
        raise ValueError("Expected four cylinder values")
    if any(
        type(value) is not int or not 0 <= value <= 255 for value in state.roughness
    ):
        raise ValueError("Invalid cylinder roughness")


class ScenarioEngine:
    def __init__(
        self, *, scenario: tuple[ScenarioEvent, ...], clock: VirtualClock
    ) -> None:
        if not isinstance(scenario, tuple) or not scenario:
            raise ValueError("Expected a nonempty timeline tuple")
        previous = -1.0
        for index, event in enumerate(scenario):
            if not isinstance(event, ScenarioEvent) or not finite_number(event.at):
                raise ValueError("Invalid scenario event")
            if event.at <= previous or (index == 0 and event.at != 0):
                raise ValueError("Timeline must start at zero and strictly increase")
            _validate_state(event.state)
            previous = event.at
        self._scenario = scenario
        self._times = tuple(event.at for event in scenario)
        self._clock = clock

    def snapshot(self) -> ScenarioSnapshot:
        elapsed = self._clock.now
        index = bisect_right(self._times, elapsed) - 1
        return ScenarioSnapshot(elapsed, self._scenario[index].state)

    def reset(self) -> None:
        self._clock.reset()
