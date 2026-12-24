import pytest

from subaru_mcp.simulator.diagnostic import (
    DiagnosticScenario,
    encode_obd,
    scenario_names,
)
from subaru_mcp.simulator.ecu import VirtualEcuError
from subaru_mcp.simulator.scenario import EngineState


@pytest.mark.parametrize("name", scenario_names())
def test_full_replay(name: str) -> None:
    scenario = DiagnosticScenario(name)
    snapshots = []
    for _ in range(11):
        snapshots.append(scenario.snapshot())
        scenario.advance(10)
    assert scenario.snapshot().state == snapshots[-1].state
    scenario.reset()
    for expected in snapshots:
        assert scenario.snapshot() == expected
        scenario.advance(10)


@pytest.mark.parametrize("seconds", [-1, float("nan"), float("inf"), True])
def test_invalid_advance(seconds: float) -> None:
    scenario = DiagnosticScenario("p0304_hot_load")
    scenario.advance(60)
    before = scenario.snapshot()
    reply = scenario.adapter.exchange("010C")
    with pytest.raises(ValueError):
        scenario.advance(seconds)
    assert scenario.snapshot() == before
    assert scenario.adapter.exchange("010C") == reply
    assert scenario.ecu.read_address(0xD9) == 8


@pytest.mark.parametrize(
    "state",
    [
        EngineState(-1, 65, 15, (0, 0, 0, 0)),
        EngineState(800, 216, 15, (0, 0, 0, 0)),
        EngineState(800, 65, 101, (0, 0, 0, 0)),
    ],
)
def test_invalid_encoding(state: EngineState) -> None:
    with pytest.raises(ValueError):
        encode_obd(state)


def test_quantization() -> None:
    assert encode_obd(EngineState(801, 65.5, 50, (0, 0, 0, 0))) == {
        4: b"\x80",
        5: b"\x6a",
        12: b"\x0c\x84",
    }


def test_local_payload_update_atomic() -> None:
    adapter = DiagnosticScenario("healthy").adapter
    before = adapter.exchange("010C")
    with pytest.raises(ValueError):
        adapter.set_obd_payloads({12: b"\x00"})
    assert adapter.exchange("010C") == before
    payloads = {12: b"\x00\x04"}
    adapter.set_obd_payloads(payloads)
    payloads[12] = b"\x00\x08"
    assert b"41 0C 00 04" in adapter.exchange("010C")


@pytest.mark.parametrize("protocol", ["3", "6"])
def test_unsupported_after_reset(protocol: str) -> None:
    scenario = DiagnosticScenario("unsupported_parameter", protocol=protocol)
    scenario.advance(100)
    scenario.reset()
    with pytest.raises(VirtualEcuError):
        scenario.ecu.read_address(0xD9)
    assert scenario.ecu.read_address(0xD8) == 0


@pytest.mark.parametrize("command", ["04", "08", "B00000D901", "A00000D901"])
def test_wire_mutation_rejected(command: str) -> None:
    scenario = DiagnosticScenario("p0304_hot_load")
    scenario.advance(60)
    for config in ("ATE0", "ATSP6", "ATCAF1", "ATH0", "ATSH7E0", "ATCRA7E8"):
        scenario.adapter.exchange(config)
    assert scenario.adapter.exchange(command) == b"?\r>"
    assert scenario.ecu.read_address(0xD9) == 8
