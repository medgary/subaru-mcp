"""Named synthetic diagnostic scenarios and local simulator binding."""

from subaru_mcp.simulator.clock import VirtualClock
from subaru_mcp.simulator.ecu import VirtualEcu
from subaru_mcp.simulator.elm import VirtualElm
from subaru_mcp.simulator.scenario import (
    EngineState,
    ScenarioEngine,
    ScenarioEvent,
    ScenarioSnapshot,
    validate_state,
)

_NAMES = (
    "healthy",
    "p0304_hot_load",
    "intermittent_misfire",
    "multiple_cylinder_misfire",
    "unsupported_parameter",
)
_ADDRESSES = (0xCE, 0xCF, 0xD8, 0xD9)
_RPM = (800, 800, 850, 1500, 2200, 2800, 3200, 3500, 2800, 1500, 800)
_COOLANT = (65, 70, 76, 82, 87, 90, 92, 93, 93, 92, 91)
_LOAD = (15, 15, 16, 30, 45, 65, 75, 85, 65, 30, 15)
_HOT = (0, 0, 0, 0, 0, 2, 8, 17, 21, 21, 21)
_INTERMITTENT = (0, 0, 2, 0, 0, 4, 0, 7, 0, 3, 0)


def scenario_names() -> tuple[str, ...]:
    return _NAMES


def encode_obd(state: EngineState) -> dict[int, bytes]:
    validate_state(state)
    return {
        4: bytes((round(state.load_pct * 255 / 100),)),
        5: bytes((round(state.coolant_c + 40),)),
        12: (state.rpm * 4).to_bytes(2, "big"),
    }


def _roughness(name: str, index: int) -> tuple[int, int, int, int]:
    if name == "p0304_hot_load":
        return (0, 0, 0, _HOT[index])
    if name == "intermittent_misfire":
        return (0, 0, 0, _INTERMITTENT[index])
    if name == "multiple_cylinder_misfire":
        return (_HOT[index], 0, 0, _HOT[index])
    return (0, 0, 0, 0)


def _timeline(name: str) -> tuple[ScenarioEvent, ...]:
    return tuple(
        ScenarioEvent(
            index * 10,
            EngineState(rpm, coolant, load, _roughness(name, index)),
        )
        for index, (rpm, coolant, load) in enumerate(
            zip(_RPM, _COOLANT, _LOAD, strict=True)
        )
    )


class DiagnosticScenario:
    def __init__(self, name: str, *, protocol: str = "6") -> None:
        if name not in _NAMES:
            raise ValueError("Unknown diagnostic scenario")
        if protocol not in ("3", "6"):
            raise ValueError("Unsupported protocol")
        self._clock = VirtualClock()
        self._engine = ScenarioEngine(scenario=_timeline(name), clock=self._clock)
        unsupported = name == "unsupported_parameter"
        self._addresses = _ADDRESSES[:3] if unsupported else _ADDRESSES
        state = self.snapshot().state
        self.ecu = VirtualEcu(
            ssm_id=b"SIM",
            rom_id=b"VIRT1",
            capabilities=bytes(47) + bytes((0xE0 if unsupported else 0xF0,)),
            memory=dict(
                zip(
                    self._addresses,
                    state.roughness[: len(self._addresses)],
                    strict=True,
                )
            ),
        )
        self.adapter = VirtualElm(self.ecu, protocol=protocol, obd=encode_obd(state))

    def snapshot(self) -> ScenarioSnapshot:
        return self._engine.snapshot()

    def _apply(self) -> None:
        state = self.snapshot().state
        self.adapter.set_obd_payloads(encode_obd(state))
        for address, value in zip(
            self._addresses, state.roughness[: len(self._addresses)], strict=True
        ):
            self.ecu.set_value(address, value)

    def advance(self, seconds: float) -> None:
        self._clock.advance(seconds)
        self._apply()

    def reset(self) -> None:
        self._engine.reset()
        self._apply()
