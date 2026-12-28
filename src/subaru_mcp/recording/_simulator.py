"""Local-only launch policy and fresh loopback discovery."""

import re
from contextlib import AsyncExitStack
from dataclasses import dataclass
from math import fsum

from subaru_mcp.collector.executor import DiagnosticReadingExecutor
from subaru_mcp.collector.model import SessionConfig
from subaru_mcp.elm.driver import ElmDriver
from subaru_mcp.obd.client import ObdClient
from subaru_mcp.recording._scenario import MAX_SCENARIO_STEP, ScenarioExecutor
from subaru_mcp.registry.model import ParameterRegistry, Protocol
from subaru_mcp.registry.resolved_catalog import (
    ResolvedParameterCatalog,
    resolve_registry,
)
from subaru_mcp.scheduler.model import PollingTask, period_ns
from subaru_mcp.simulator.diagnostic import DiagnosticScenario, scenario_names
from subaru_mcp.simulator.server import SimulatorServer
from subaru_mcp.ssm.client import SsmClient
from subaru_mcp.ssm.factory import create_ssm_transport
from subaru_mcp.ssm.policy import SsmReadPolicy
from subaru_mcp.telemetry.capture import CaptureLimits, ThresholdRule
from subaru_mcp.telemetry.clock import SystemClock
from subaru_mcp.transport.tcp import TcpTransport

MAX_TASKS = 32
_DEFAULT_LIMITS = CaptureLimits(64, 16, 8, 8)


@dataclass(frozen=True)
class SimulatorProfile:
    profile_id: str
    protocol: Protocol
    code: str
    registry: ParameterRegistry
    initial_ids: tuple[str, ...]
    rule: ThresholdRule | None = None
    limits: CaptureLimits = _DEFAULT_LIMITS
    scenario: str = "healthy"
    scenario_step: int = 0

    def __post_init__(self) -> None:
        if (
            not isinstance(self.protocol, Protocol)
            or self.code
            not in (("6",) if self.protocol is Protocol.OBD else ("6", "3"))
            or not isinstance(self.registry, ParameterRegistry)
            or not isinstance(self.profile_id, str)
            or not re.fullmatch(r"[a-z][a-z0-9_]*", self.profile_id)
            or type(self.initial_ids) is not tuple
            or type(self.scenario) is not str
            or self.scenario not in scenario_names()
            or (self.protocol is Protocol.OBD and self.scenario != "healthy")
            or type(self.scenario_step) is not int
            or not 0 <= self.scenario_step <= MAX_SCENARIO_STEP
        ):
            raise ValueError("invalid_profile")

    def validate(self) -> None:
        if len(self.initial_ids) > MAX_TASKS:
            raise ValueError("limit_exceeded")
        if len(set(self.initial_ids)) != len(self.initial_ids):
            raise ValueError("invalid_profile")
        try:
            params = tuple(self.registry.get(name) for name in self.initial_ids)
        except KeyError as exc:
            raise ValueError("invalid_profile") from exc
        if any(p.protocol is not self.protocol for p in params):
            raise ValueError("invalid_profile")
        check_rates(tuple(p.target_hz for p in params))

    def schedule(
        self, catalog: ResolvedParameterCatalog, now: int
    ) -> tuple[PollingTask, ...]:
        return tuple(
            PollingTask(
                catalog.get(name),
                period_ns(catalog.get(name).definition.target_hz),
                now,
            )
            for name in self.initial_ids
        )


def check_rates(rates: tuple[float, ...]) -> None:
    if (
        len(rates) > MAX_TASKS
        or any(not 0.1 <= hz <= 20 for hz in rates)
        or fsum(rates) > 50
    ):
        raise ValueError("limit_exceeded")


async def discover(
    resources: AsyncExitStack,
    profile: SimulatorProfile,
    config: SessionConfig,
    clock: SystemClock,
) -> tuple[TcpTransport, DiagnosticReadingExecutor, ResolvedParameterCatalog]:
    scenario = DiagnosticScenario(profile.scenario, protocol=profile.code)
    server = SimulatorServer(scenario.adapter)
    resources.push_async_callback(server.close)
    await server.start()
    wire = TcpTransport("127.0.0.1", server.port, timeout=5)
    resources.push_async_callback(wire.close)
    await wire.connect()
    driver = ElmDriver(wire, timeout=5)
    if profile.protocol is Protocol.OBD:
        for command in ("ATE0", "ATL0", "ATS0"):
            await driver.command(command)
        obd = ObdClient(driver)
        evidence = await obd.discover_evidence()
        catalog = resolve_registry(profile.registry, obd_evidence=evidence)
        executor = ScenarioExecutor(
            config,
            clock,
            scenario=scenario,
            step=profile.scenario_step,
            obd_client=obd,
        )
    else:
        policy = SsmReadPolicy(profile.registry, b"SIM", b"VIRT1")
        ssm = SsmClient(
            create_ssm_transport(driver, {"code": profile.code}, policy=policy)
        )
        resources.push_async_callback(ssm.close)
        catalog = resolve_registry(
            profile.registry, ssm_identity=await ssm.initialize()
        )
        executor = ScenarioExecutor(
            config,
            clock,
            scenario=scenario,
            step=profile.scenario_step,
            ssm_client=ssm,
        )
    return wire, executor, catalog
