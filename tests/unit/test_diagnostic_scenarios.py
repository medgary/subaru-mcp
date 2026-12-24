import itertools

import pytest

from subaru_mcp.simulator.diagnostic import (
    DiagnosticScenario,
    encode_obd,
    scenario_names,
)
from subaru_mcp.simulator.ecu import VirtualEcuError
from subaru_mcp.simulator.scenario import EngineState

NAMES = (
    "healthy",
    "p0304_hot_load",
    "intermittent_misfire",
    "multiple_cylinder_misfire",
    "unsupported_parameter",
)
ADDRESSES = (0xCE, 0xCF, 0xD8, 0xD9)


def test_catalog() -> None:
    assert scenario_names() == NAMES


@pytest.mark.parametrize("name", NAMES)
def test_initial_and_replay(name: str) -> None:
    scenario = DiagnosticScenario(name)
    initial = scenario.snapshot()
    assert initial.elapsed == 0
    scenario.advance(60)
    later = scenario.snapshot()
    scenario.reset()
    assert scenario.snapshot() == initial
    scenario.advance(60)
    assert scenario.snapshot() == later


def test_unknown_name() -> None:
    with pytest.raises(ValueError):
        DiagnosticScenario("unknown")


def test_invalid_protocol() -> None:
    with pytest.raises(ValueError):
        DiagnosticScenario("healthy", protocol="9")


@pytest.mark.parametrize(
    "state, expected",
    [
        (
            EngineState(800, 65, 0, (0, 0, 0, 0)),
            {4: b"\x00", 5: b"\x69", 12: b"\x0c\x80"},
        ),
        (
            EngineState(16383, 215, 100, (0, 0, 0, 0)),
            {4: b"\xff", 5: b"\xff", 12: b"\xff\xfc"},
        ),
        (
            EngineState(0, -40, 50, (0, 0, 0, 0)),
            {4: b"\x80", 5: b"\x00", 12: b"\x00\x00"},
        ),
    ],
)
def test_obd_encoding(state: EngineState, expected: dict[int, bytes]) -> None:
    assert encode_obd(state) == expected


def test_healthy() -> None:
    scenario = DiagnosticScenario("healthy")
    for _ in range(11):
        assert scenario.snapshot().state.roughness == (0, 0, 0, 0)
        scenario.advance(10)


def test_hot_load() -> None:
    scenario = DiagnosticScenario("p0304_hot_load")
    for expected in (0, 0, 0, 0, 0, 2, 8, 17, 21, 21, 21):
        state = scenario.snapshot().state
        assert state.roughness == (0, 0, 0, expected)
        scenario.advance(10)


def test_intermittent() -> None:
    scenario = DiagnosticScenario("intermittent_misfire")
    values = []
    for _ in range(11):
        values.append(scenario.snapshot().state.roughness[3])
        scenario.advance(10)
    assert values[0] == 0
    assert any(value > 0 for value in values)
    assert any(a > 0 and b == 0 for a, b in itertools.pairwise(values))


def test_multiple() -> None:
    scenario = DiagnosticScenario("multiple_cylinder_misfire")
    scenario.advance(60)
    assert sum(value > 0 for value in scenario.snapshot().state.roughness) >= 2


@pytest.mark.parametrize("protocol", ["3", "6"])
def test_binding(protocol: str) -> None:
    scenario = DiagnosticScenario("p0304_hot_load", protocol=protocol)
    adapter = scenario.adapter
    ecu = scenario.ecu
    adapter.exchange("ATE0")
    adapter.exchange("ATS0")
    scenario.advance(60)
    state = scenario.snapshot().state
    assert tuple(ecu.read_address(address) for address in ADDRESSES) == state.roughness
    for pid, payload in encode_obd(state).items():
        assert (
            adapter.exchange(f"01{pid:02X}")
            == (f"41{pid:02X}" + payload.hex().upper() + "\r>").encode()
        )
    scenario.reset()
    assert scenario.adapter is adapter
    assert scenario.ecu is ecu
    assert ecu.read_address(0xD9) == 0
    assert adapter.exchange("010C") == b"410C0C80\r>"


def test_unsupported() -> None:
    scenario = DiagnosticScenario("unsupported_parameter")
    identity = scenario.ecu.handle_request(b"\xaa", is_can=True)
    assert identity[9 + 47] & 0xF0 == 0xE0
    with pytest.raises(VirtualEcuError):
        scenario.ecu.read_address(0xD9)
    scenario.advance(60)
    with pytest.raises(VirtualEcuError):
        scenario.ecu.read_address(0xD9)


def test_isolation_and_atomicity() -> None:
    first = DiagnosticScenario("p0304_hot_load")
    second = DiagnosticScenario("p0304_hot_load")
    first.advance(60)
    before = first.snapshot()
    with pytest.raises(ValueError):
        first.advance(-1)
    assert first.snapshot() == before
    assert first.ecu.read_address(0xD9) == 8
    assert second.ecu.read_address(0xD9) == 0
    assert second.snapshot().elapsed == 0
