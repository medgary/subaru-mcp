"""Execute a single read-only diagnostic polling task."""

from subaru_mcp.collector.model import SessionConfig
from subaru_mcp.obd.client import ObdClient, ObdReading
from subaru_mcp.registry.capability import CapabilityStatus
from subaru_mcp.registry.model import Protocol
from subaru_mcp.scheduler.model import PollingTask
from subaru_mcp.ssm.client import SsmClient, SsmReading
from subaru_mcp.telemetry.clock import Clock, finish_request, start_request
from subaru_mcp.telemetry.mapper import map_reading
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

    async def execute(self, task: PollingTask, *, sequence: int) -> TelemetrySample:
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
        started_ns = start_request(self._clock)
        reading: ObdReading | SsmReading
        if isinstance(self._client, ObdClient):
            reading = await self._client.read(definition.address)
        else:
            reading = await self._client.read_address(definition.address)
        timing = finish_request(self._clock, started_ns)
        return map_reading(
            definition,
            reading,
            timing,
            session_id=self._config.session_id,
            sequence=sequence,
        )
