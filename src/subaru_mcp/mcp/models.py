"""Strict wire types and tool catalog shared by validation and discovery."""

from typing import Annotated, Any, Literal

from mcp.types import Tool
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)
from pydantic.json_schema import SkipJsonSchema

from subaru_mcp.recording._metadata import FailureCategory
from subaru_mcp.registry.capability import ReasonCode
from subaru_mcp.storage._records import ArchiveStatus
from subaru_mcp.telemetry.capture import CloseReason, RuleStatus
from subaru_mcp.telemetry.quality import DataQuality, FailureKind


def _index(value: str) -> str:
    if int(value) > 2**63 - 1:
        raise ValueError("outside int64")
    return value


Index = Annotated[str, Field(pattern=r"^(0|[1-9][0-9]{0,18})$"), AfterValidator(_index)]
Name = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
SessionId = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}$")]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


# ---------------------------------------------------------------------------
# Shared types used by both standard and extended models
# ---------------------------------------------------------------------------


class Limits(Model):
    page: int = 100
    stats: int = 10000
    profile: int = 32
    overrides: int = 32
    min_hz: float = 0.1
    max_hz: int = 20
    total_hz: int = 50
    message_bytes: int = 262144


class Parameter(Model):
    parameter_id: Name
    unit: str | None
    status: Literal["supported", "unsupported", "unknown", "historical"]


# ---------------------------------------------------------------------------
# Diagnostic metadata (Sprint 08) — separate models to preserve old schemas
# ---------------------------------------------------------------------------


class ActiveTask(Model):
    """One active polling task with exactly four fields."""

    parameter_id: Name
    target_hz: Annotated[float, Field(ge=0.1, le=20)]
    interval_ns: Annotated[str, Field(pattern=r"^[1-9][0-9]{0,18}$")]
    priority: Literal["low", "normal", "high", "critical"]


class ExtendedParameter(Parameter):
    reason_code: ReasonCode


class ExtendedCapabilities(Model):
    """Extended capabilities with reason_code for each parameter."""

    mode: Literal["replay", "simulator"]
    discovered: bool
    operations: list[str]
    parameters: list[ExtendedParameter]
    limits: Limits
    archive_status: ArchiveStatus | None


class Status(Model):
    session_id: SessionId | None
    protocol: Literal["obd", "ssm"] | None
    state: Literal[
        "idle",
        "starting",
        "running",
        "stopping",
        "stopped",
        "failed",
        "open",
        "incomplete",
    ]
    revision: Index | None
    pending: bool
    committed_revision: Index | None
    committed_polls: Index
    archive_status: ArchiveStatus | None


class ExtendedStatus(Status):
    model_config = ConfigDict(
        json_schema_extra={
            "allOf": [
                {
                    "if": {
                        "properties": {"state": {"const": "running"}},
                        "required": ["state"],
                    },
                    "then": {"properties": {"active_tasks": {"type": "array"}}},
                    "else": {"properties": {"active_tasks": {"type": "null"}}},
                },
                {
                    "if": {
                        "properties": {"state": {"const": "running"}},
                        "required": ["state"],
                    },
                    "then": {"properties": {"rule_status": {"not": {"type": "null"}}}},
                },
                {
                    "if": {
                        "properties": {"state": {"const": "idle"}},
                        "required": ["state"],
                    },
                    "then": {"properties": {"rule_status": {"type": "null"}}},
                },
                {
                    "if": {
                        "properties": {"state": {"const": "failed"}},
                        "required": ["state"],
                    },
                    "then": {
                        "properties": {"failure_category": {"not": {"type": "null"}}}
                    },
                    "else": {"properties": {"failure_category": {"type": "null"}}},
                },
            ]
        }
    )
    active_tasks: list[ActiveTask] | None = Field(max_length=32)
    rule_status: RuleStatus | None
    failure_category: FailureCategory | None

    @model_validator(mode="after")
    def _visibility_contract(self) -> "ExtendedStatus":
        if (self.state == "running") != (self.active_tasks is not None):
            raise ValueError("active_tasks must be a list exactly when running")
        if self.state == "running" and self.rule_status is None:
            raise ValueError("running requires rule_status")
        if self.state == "idle" and self.rule_status is not None:
            raise ValueError("idle must not expose a rule status")
        if (self.state == "failed") != (self.failure_category is not None):
            raise ValueError("failure_category must be present exactly when failed")
        return self


class Start(Model):
    profile_id: Name


class Session(Model):
    session_id: SessionId


class Input(Model):
    # Omitted fields use internal defaults. Explicit JSON null is not a value.
    @field_validator("*", mode="before")
    @classmethod
    def reject_null(cls, value: object) -> object:
        if value is None:
            raise ValueError("Null argument")
        return value


class Change(Input):
    parameter_id: Name
    enabled: bool | SkipJsonSchema[None] = Field(default_factory=lambda: None)
    target_hz: Annotated[float, Field(ge=0.1, le=20)] | SkipJsonSchema[None] = Field(
        default_factory=lambda: None
    )
    priority: Literal["low", "normal", "high", "critical"] | SkipJsonSchema[None] = (
        Field(default_factory=lambda: None)
    )


class Configure(Session):
    expected_revision: Index
    overrides: list[Change] = Field(min_length=1, max_length=32)


class PageRequest(Session, Input):
    limit: int = Field(default=50, ge=1, le=100)
    parameter_id: Name | SkipJsonSchema[None] = Field(default_factory=lambda: None)


class Samples(PageRequest):
    from_sequence: Index = "0"


class Events(PageRequest):
    from_trigger_sequence: Index = "0"


class Stats(Session):
    from_sequence: Index
    to_sequence: Index


class Capabilities(Model):
    mode: Literal["replay", "simulator"]
    discovered: bool
    operations: list[str]
    parameters: list[Parameter]
    limits: Limits
    archive_status: ArchiveStatus | None


class Started(Session):
    state: Literal["running", "stopping", "stopped", "failed"]


class Stopped(Model):
    state: Literal["stopped", "failed"]
    archive_status: ArchiveStatus | None


class Accepted(Model):
    accepted: bool
    revision: Index


class Integer(Model):
    type: Literal["integer"]
    value: Annotated[str, Field(pattern=r"^-?(0|[1-9][0-9]{0,18})$")]


class Real(Model):
    type: Literal["real"]
    value: float


class Sample(Model):
    sequence: Index
    revision: Index
    parameter_id: Name
    timestamp_utc: str
    monotonic_ns: Index
    latency_ns: Index
    quality: DataQuality
    value: Integer | Real | None
    unit: str | None
    failure_kind: FailureKind | None


class Event(Model):
    trigger_sequence: Index
    parameter_id: Name
    unit: str | None
    threshold: Integer | Real
    close_reason: CloseReason
    requested_before: Index
    requested_after: Index
    before_count: Index
    after_count: Index
    first_sequence: Index
    last_sequence: Index


class Page(Model):
    archive_status: ArchiveStatus
    next_key: Index | None


class SamplePage(Page):
    items: list[Sample]


class EventPage(Page):
    items: list[Event]


class Failure(Model):
    kind: FailureKind
    count: Index


class Metrics(Model):
    parameter_id: Name
    attempts: Index
    successes: Index
    failures: list[Failure]
    attempt_hz: float | None
    success_hz: float | None
    p50_ns: Index
    p95_ns: Index
    age_ns: Index | None


class Statistics(Model):
    archive_status: ArchiveStatus
    start_ns: Index | None
    end_ns: Index | None
    items: list[Metrics]


TOOLS: dict[str, tuple[str, type[Model], type[Model], str]] = {
    "get_capabilities": (
        "read",
        Model,
        Capabilities,
        "List available operations, parameters and limits.",
    ),
    "get_status": (
        "read",
        Model,
        Status,
        "Inspect the selected session and committed progress.",
    ),
    "query_samples": (
        "read",
        Samples,
        SamplePage,
        "Read results from an inclusive sequence key.",
    ),
    "get_events": (
        "read",
        Events,
        EventPage,
        "Read closed event summaries by trigger sequence.",
    ),
    "get_stats": (
        "read",
        Stats,
        Statistics,
        "Aggregate an inclusive range of up to 10000 polls.",
    ),
    "start_logging": (
        "control",
        Start,
        Started,
        "Start the local simulator profile named local.",
    ),
    "stop_logging": (
        "control",
        Session,
        Stopped,
        "Stop recording and await archive finalization.",
    ),
    "configure_logging": (
        "configure",
        Configure,
        Accepted,
        "Submit one atomic update for the next polling boundary.",
    ),
}


def response_model(name: str, diagnostic_metadata: bool) -> type[Model]:
    if diagnostic_metadata:
        if name == "get_status":
            return ExtendedStatus
        if name == "get_capabilities":
            return ExtendedCapabilities
    return TOOLS[name][2]


def describe(name: str, *, diagnostic_metadata: bool = False) -> dict[str, Any]:
    _, request, _, description = TOOLS[name]
    response = response_model(name, diagnostic_metadata)
    return Tool(
        name=name,
        description=description,
        inputSchema=request.model_json_schema(),
        outputSchema=response.model_json_schema(),
    ).model_dump(mode="json", exclude_none=True, by_alias=True)
