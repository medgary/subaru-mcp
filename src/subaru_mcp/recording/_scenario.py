"""Advance a named diagnostic scenario on the polling sequence, not wall time."""

from subaru_mcp.collector.executor import DiagnosticReadingExecutor
from subaru_mcp.collector.model import SessionConfig
from subaru_mcp.collector.outcome import DiagnosticOutcome
from subaru_mcp.obd.client import ObdClient
from subaru_mcp.scheduler.model import PollingTask
from subaru_mcp.simulator.diagnostic import DiagnosticScenario
from subaru_mcp.ssm.client import SsmClient
from subaru_mcp.telemetry.clock import Clock
from subaru_mcp.telemetry.model import TelemetrySample

MAX_SCENARIO_STEP = 10
MAX_SCENARIO_SECONDS = 100


class ScenarioExecutor(DiagnosticReadingExecutor):
    """Advance one scenario instance synchronously before each valid read."""

    def __init__(
        self,
        config: SessionConfig,
        clock: Clock,
        *,
        scenario: DiagnosticScenario,
        step: int,
        obd_client: ObdClient | None = None,
        ssm_client: SsmClient | None = None,
    ) -> None:
        super().__init__(
            config,
            clock,
            obd_client=obd_client,
            ssm_client=ssm_client,
        )
        if not isinstance(scenario, DiagnosticScenario):
            raise ValueError("Invalid diagnostic scenario")  # noqa: TRY004
        if type(step) is not int or not 0 <= step <= MAX_SCENARIO_STEP:
            raise ValueError("Invalid scenario step")
        self._scenario = scenario
        self._step = step
        self._applied_seconds = 0

    def _advance_to(self, sequence: int) -> None:
        target = min(MAX_SCENARIO_SECONDS, sequence * self._step)
        if target > self._applied_seconds:
            self._scenario.advance(target - self._applied_seconds)
            self._applied_seconds = target

    async def execute(self, task: PollingTask, *, sequence: int) -> TelemetrySample:
        self._validate(task, sequence)
        self._advance_to(sequence)
        return await super().execute(task, sequence=sequence)

    async def execute_record(
        self, task: PollingTask, *, sequence: int
    ) -> DiagnosticOutcome:
        self._validate(task, sequence)
        self._advance_to(sequence)
        return await super().execute_record(task, sequence=sequence)
