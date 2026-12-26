"""Execute a single read-only diagnostic polling task."""

from subaru_mcp.collector.failure import classify_failure
from subaru_mcp.collector.model import SessionConfig
from subaru_mcp.collector.outcome import DiagnosticOutcome
from subaru_mcp.elm.driver import ElmCommandRejected
from subaru_mcp.obd.client import ObdClient, ObdReading
from subaru_mcp.registry.capability import CapabilityStatus
from subaru_mcp.registry.mapping import RomRaiderMappingError
from subaru_mcp.registry.model import ParameterDefinition, Protocol
from subaru_mcp.scheduler.model import PollingTask
from subaru_mcp.ssm.client import SsmClient, SsmReading
from subaru_mcp.telemetry.clock import (
    Clock,
    RequestTiming,
    finish_request,
    start_request,
)
from subaru_mcp.telemetry.mapper import map_failure, map_reading
from subaru_mcp.telemetry.model import TelemetrySample


class DiagnosticReadingExecutor:
    def __init__(
        self,
        config: SessionConfig,
        clock: Clock,
        *,
        obd_client: ObdClient | None = None,
        ssm_client: SsmClient | None = None,
    ) -> None:
        if not isinstance(config, SessionConfig):
            raise ValueError("Invalid session configuration")  # noqa: TRY004
        if not callable(getattr(clock, "utc_now", None)) or not callable(
            getattr(clock, "monotonic_ns", None)
        ):
            raise ValueError("Invalid clock")  # noqa: TRY004
        client: ObdClient | SsmClient
        if config.protocol is Protocol.OBD:
            if not isinstance(obd_client, ObdClient) or ssm_client is not None:
                raise ValueError("OBD session requires only an OBD client")
            client = obd_client
        else:
            if not isinstance(ssm_client, SsmClient) or obd_client is not None:
                raise ValueError("SSM session requires only an SSM client")
            client = ssm_client
        self._config = config
        self._clock = clock
        self._client = client

    @property
    def config(self) -> SessionConfig:
        return self._config

    @property
    def clock(self) -> Clock:
        return self._clock

    def validate_profile(self, tasks: tuple[PollingTask, ...]) -> None:
        if isinstance(self._client, SsmClient):
            for task in tasks:
                self._client.require_definition(
                    task.parameter.definition, for_read=False
                )

    def _validate(self, task: PollingTask, sequence: int) -> ParameterDefinition:
        if not isinstance(task, PollingTask):
            raise ValueError("Invalid polling task")  # noqa: TRY004
        if type(sequence) is not int or sequence < 0:
            raise ValueError("Invalid sequence")
        definition = task.parameter.definition
        if task.parameter.status is not CapabilityStatus.SUPPORTED:
            raise ValueError("Parameter is not supported")
        if definition.protocol is not self._config.protocol:
            raise ValueError("Task protocol does not match session")
        if definition.protocol is Protocol.SSM and definition.byte_length != 1:
            raise ValueError("Multibyte SSM polling is not supported")
        if isinstance(self._client, SsmClient):
            self._client.require_definition(definition)
        return definition

    async def _read(self, address: int) -> ObdReading | SsmReading:
        if isinstance(self._client, ObdClient):
            return await self._client.read(address)
        return await self._client.read_address(address)

    async def execute(self, task: PollingTask, *, sequence: int) -> TelemetrySample:
        definition = self._validate(task, sequence)
        started_ns = start_request(self._clock)
        reading = await self._read(definition.address)
        timing = finish_request(self._clock, started_ns)
        return map_reading(
            definition,
            reading,
            timing,
            session_id=self._config.session_id,
            sequence=sequence,
        )

    async def execute_record(
        self, task: PollingTask, *, sequence: int
    ) -> DiagnosticOutcome:
        definition = self._validate(task, sequence)
        started_ns = start_request(self._clock)
        try:
            reading = await self._read(definition.address)
        except ElmCommandRejected:
            # Local policy refused the exchange before a diagnostic request.
            raise
        except Exception as error:  # noqa: BLE001
            try:
                timing = finish_request(self._clock, started_ns)
            except Exception as secondary:
                raise error from secondary
            return self._failure(definition, timing, sequence, error)
        timing = finish_request(self._clock, started_ns)
        try:
            sample = map_reading(
                definition,
                reading,
                timing,
                session_id=self._config.session_id,
                sequence=sequence,
            )
        except RomRaiderMappingError as error:
            return self._failure(definition, timing, sequence, error, raw=reading.raw)
        return DiagnosticOutcome(sample)

    def _failure(
        self,
        definition: ParameterDefinition,
        timing: RequestTiming,
        sequence: int,
        error: Exception,
        *,
        raw: bytes | tuple[str, ...] | None = None,
    ) -> DiagnosticOutcome:
        try:
            reason = str(error)
            record = map_failure(
                definition,
                timing,
                session_id=self._config.session_id,
                sequence=sequence,
                kind=classify_failure(error),
                reason=reason if reason.strip() else type(error).__name__,
                raw=raw,
            )
            return DiagnosticOutcome(record, error)
        except Exception as secondary:
            raise error from secondary
