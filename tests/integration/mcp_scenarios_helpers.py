"""Independent expectations and local harness helpers for Sprint 08.3."""

import asyncio
import hashlib
import json
import re
import sys
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import Any

from subaru_mcp.collector.model import SessionConfig
from subaru_mcp.recording import RecordingService, SimulatorProfile
from subaru_mcp.telemetry.capture import ThresholdRule
from subaru_mcp.telemetry.clock import Clock

ALL_RIGHTS = frozenset({"read", "control", "configure"})
MODES = ("obd-can", "ssm-can", "ssm-kline")
SSM_MODES = ("ssm-can", "ssm-kline")
SCENARIOS = (
    "healthy",
    "p0304_hot_load",
    "intermittent_misfire",
    "multiple_cylinder_misfire",
    "unsupported_parameter",
)
BASELINE_NORMAL_DIGEST = (
    "63d5c660ef75700e7d00d517566fc4f0bf8c2fafd2f2e0da473ffd4b1a141c06"
)
BASELINE_EXTENDED_DIGEST = (
    "0d9681b318d3d679ea639861fa664311629119787e488ba56dd77803b3dcf567"
)

# Values copied from the accepted scenario specification, not from production code.
RPM = (800, 800, 850, 1500, 2200, 2800, 3200, 3500, 2800, 1500, 800)
COOLANT = (65, 70, 76, 82, 87, 90, 92, 93, 93, 92, 91)
LOAD = (15, 15, 16, 30, 45, 65, 75, 85, 65, 30, 15)
HOT = (0, 0, 0, 0, 0, 2, 8, 17, 21, 21, 21)
INTERMITTENT = (0, 0, 2, 0, 0, 4, 0, 7, 0, 3, 0)


def phase_index(sequence: int, step: int) -> int:
    """Archived poll sequence maps to the frozen discrete scenario table."""
    return min(10, (sequence * step) // 10)


def expected_ssm_state(scenario: str, index: int) -> tuple[int, int, int, int]:
    """Synthetic roughness vector for one scenario phase."""
    if scenario == "p0304_hot_load":
        return (0, 0, 0, HOT[index])
    if scenario == "intermittent_misfire":
        return (0, 0, 0, INTERMITTENT[index])
    if scenario == "multiple_cylinder_misfire":
        return (HOT[index], 0, 0, HOT[index])
    return (0, 0, 0, 0)


def expected_value(
    scenario: str, step: int, sequence: int, parameter_id: str
) -> int | float:
    """Expected telemetry value including the documented OBD byte quantization."""
    index = phase_index(sequence, step)
    if parameter_id.startswith("roughness_"):
        cylinder = int(parameter_id.removeprefix("roughness_")) - 1
        return expected_ssm_state(scenario, index)[cylinder]
    if parameter_id == "rpm":
        return float(RPM[index])
    if parameter_id == "coolant":
        return float(COOLANT[index])
    if parameter_id == "load":
        encoded = round(LOAD[index] * 255 / 100)
        return encoded * 100 / 255
    raise AssertionError(f"Unknown CLI parameter: {parameter_id}")


def make_profile(
    mode: str,
    *,
    scenario: str = "healthy",
    step: int = 0,
    rule: ThresholdRule | None = None,
) -> SimulatorProfile:
    from subaru_mcp.mcp.__main__ import simulator

    return simulator(mode, scenario=scenario, scenario_step=step, trigger=rule)


def service_for(
    path: Path,
    mode: str,
    *,
    scenario: str = "healthy",
    step: int = 0,
    rule: ThresholdRule | None = None,
    rights: frozenset[str] = ALL_RIGHTS,
) -> RecordingService:
    return RecordingService(
        path,
        profile=make_profile(mode, scenario=scenario, step=step, rule=rule),
        permissions=rights,
    )


@asynccontextmanager
async def discovered(profile: SimulatorProfile, clock: Clock):
    """Use the embedded loopback simulator with an injected telemetry clock."""
    from subaru_mcp.recording._simulator import discover

    async with AsyncExitStack() as resources:
        wire, executor, catalog = await discover(
            resources,
            profile,
            SessionConfig("s83-clock", profile.protocol),
            clock,
        )
        yield wire, executor, catalog


async def run_rejected(
    args: list[str], *, timeout: float = 15.0
) -> tuple[int, bytes, bytes]:
    """Run an expected configuration error with bounded stdin and capture."""
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "subaru_mcp.mcp",
        *args,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        async with asyncio.timeout(timeout):
            stdout, stderr = await process.communicate()
    except TimeoutError:
        process.kill()
        await process.wait()
        raise AssertionError("MCP configuration process did not terminate") from None
    assert process.returncode is not None
    return process.returncode, stdout, stderr


def tools_digest(tools: dict[str, Any]) -> str:
    canonical = json.dumps(
        list(tools.values()),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def ssm_read_addresses(commands: tuple[str, ...] | list[str], code: str) -> list[int]:
    """Decode only exact SSM single-read requests for the selected transport."""
    assert code in ("3", "6")
    prefix = "A800" if code == "6" else "05A800"
    pattern = re.compile(rf"^{prefix}[0-9A-F]{{6}}$")
    return [int(command[-6:], 16) for command in commands if pattern.fullmatch(command)]


def successful_samples(polls: list[Any]) -> list[Any]:
    """Archived polls whose records are successful telemetry measurements."""
    from subaru_mcp.telemetry.model import TelemetrySample

    return [poll for poll in polls if isinstance(poll.record, TelemetrySample)]
