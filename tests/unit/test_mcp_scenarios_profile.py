"""M21/M23 direct SimulatorProfile validation for the new scenario fields."""

from dataclasses import replace

import pytest

from subaru_mcp.mcp.__main__ import simulator
from subaru_mcp.telemetry.capture import ThresholdRule


@pytest.mark.parametrize(
    "changes",
    [
        {"scenario": 1},
        {"scenario": None},
        {"scenario": "unknown"},
        {"scenario": "p0304_hot_load"},
        {"scenario_step": True},
        {"scenario_step": False},
        {"scenario_step": 1.0},
        {"scenario_step": "1"},
        {"scenario_step": None},
        {"scenario_step": -1},
        {"scenario_step": 11},
    ],
)
def test_simulator_profile_rejects_invalid_scenario_and_step_types(changes):
    base = simulator("obd-can")
    with pytest.raises(ValueError, match="invalid_profile"):
        replace(base, **changes)


def test_m23_1_direct_api_still_accepts_unavailable_or_mismatched_rule():
    rule = ThresholdRule("roughness_4", "%", 500)
    profile = simulator(
        "ssm-can",
        scenario="unsupported_parameter",
        scenario_step=1,
        trigger=rule,
    )
    assert profile.rule is rule
    assert profile.scenario == "unsupported_parameter"
    assert profile.scenario_step == 1
    profile.validate()
