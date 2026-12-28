"""Project internal telemetry onto the public wire contract."""

import re
from typing import Any
from uuid import uuid4

from subaru_mcp.mcp import models as m
from subaru_mcp.recording import RecordingService
from subaru_mcp.registry.model import Priority
from subaru_mcp.replay import ReplaySession
from subaru_mcp.replay._stats import Statistics
from subaru_mcp.replay.session import EventView, SampleView
from subaru_mcp.scheduler.configuration import PollingOverride
from subaru_mcp.storage._records import ArchiveStatus


def decimal(n: int | None) -> str | None:
    return None if n is None else str(n)


def unit(text: str | None) -> str | None:
    # Never relay arbitrary archive text.
    return (
        text
        if text
        in {
            "rpm",
            "%",
            "C",
            "°C",
            "count",
            "misfire count",
            "g/s",
            "kPa",
            "km/h",
            "V",
            "deg",
            "ms",
        }
        else None
    )


def number(n: float) -> m.Integer | m.Real:
    if isinstance(n, int):
        return m.Integer(type="integer", value=str(n))
    return m.Real(type="real", value=n)


def sample(row: SampleView) -> m.Sample:
    return m.Sample(
        sequence=str(row.sequence),
        revision=str(row.revision),
        parameter_id=row.parameter_id,
        timestamp_utc=row.timestamp_utc.isoformat(),
        monotonic_ns=str(row.monotonic_ns),
        latency_ns=str(row.latency_ns),
        quality=row.quality,
        value=None if row.value is None else number(row.value),
        unit=unit(row.unit),
        failure_kind=row.failure_kind,
    )


def event(row: EventView) -> m.Event:
    return m.Event(
        trigger_sequence=str(row.trigger_sequence),
        parameter_id=row.rule.parameter_id,
        threshold=number(row.rule.threshold),
        unit=unit(row.rule.unit),
        close_reason=row.close_reason,
        requested_before=str(row.requested_before),
        requested_after=str(row.requested_after),
        before_count=str(row.before_count),
        after_count=str(row.after_count),
        first_sequence=str(row.first_sequence),
        last_sequence=str(row.last_sequence),
    )


def statistics(data: Statistics) -> m.Statistics:
    return m.Statistics(
        archive_status=data.archive_status,
        start_ns=decimal(data.start_ns),
        end_ns=decimal(data.end_ns),
        items=[
            m.Metrics(
                parameter_id=name,
                attempts=str(row.attempts),
                successes=str(row.successes),
                failures=[
                    m.Failure(kind=k, count=str(v)) for k, v in row.failures.items()
                ],
                attempt_hz=row.attempt_hz,
                success_hz=row.success_hz,
                p50_ns=str(row.p50_ns),
                p95_ns=str(row.p95_ns),
                age_ns=decimal(row.age_ns),
            )
            for name, row in data.items.items()
        ],
    )


class Application:
    def __init__(
        self,
        source: ReplaySession | RecordingService,
        rights: frozenset[str],
        *,
        diagnostic_metadata: bool = False,
    ) -> None:
        self.source = source
        # Replay never supports diagnostic metadata — force flag off
        self.diagnostic_metadata = diagnostic_metadata and not isinstance(
            source, ReplaySession
        )
        self.public_id: str | None = None
        if isinstance(source, ReplaySession):
            rights = rights & {"read"}
            # Only the recorder's UUID4 format is safe to publish unchanged.
            label = source.session.session_id
            self.public_id = (
                label
                if re.fullmatch(r"[a-f0-9]{12}4[a-f0-9]{3}[89ab][a-f0-9]{15}", label)
                else uuid4().hex
            )
        self.names = tuple(
            name for name, (right, *_) in m.TOOLS.items() if right in rights
        )

    async def _status(self) -> m.Status:
        if isinstance(self.source, ReplaySession):
            info = self.source.session
            revision, _ = self.source.profile_summary()
            return m.Status.model_validate(
                {
                    "session_id": self.public_id,
                    "protocol": info.protocol.value,
                    "state": info.collector_state.value
                    if info.collector_state
                    else info.archive_status,
                    "revision": str(revision),
                    "pending": False,
                    "committed_revision": str(revision),
                    "committed_polls": str(self.source.poll_count),
                    "archive_status": info.archive_status,
                }
            )
        extra: dict[str, object] = {}
        if self.diagnostic_metadata:
            status, tasks = self.source.get_status_and_tasks()
            extra["active_tasks"] = (
                None
                if tasks is None
                else [
                    {
                        "parameter_id": t.parameter_id,
                        "target_hz": t.target_hz,
                        "interval_ns": str(t.interval_ns),
                        "priority": t.priority.value,
                    }
                    for t in tasks
                ]
            )
            extra["rule_status"] = status.rule_status
            extra["failure_category"] = status.failure_category
        else:
            status = await self.source.get_status()
        model = m.ExtendedStatus if self.diagnostic_metadata else m.Status
        return model.model_validate(
            {
                "session_id": status.session_id,
                "protocol": status.protocol.value if status.protocol else None,
                "state": status.state,
                "revision": decimal(status.revision),
                "pending": status.pending,
                "committed_revision": decimal(status.committed_revision),
                "committed_polls": str(status.committed_polls),
                "archive_status": status.archive_status,
                **extra,
            }
        )

    async def _capabilities(self) -> m.Capabilities:
        archive: ArchiveStatus | None
        if isinstance(self.source, ReplaySession):
            _, historical = self.source.profile_summary()
            params = [
                m.Parameter(parameter_id=name, unit=unit(label), status="historical")
                for name, label in historical
            ]
            discovered = True
            archive = self.source.session.archive_status
        else:
            discovered, entries = self.source.parameter_status()
            params = [
                m.Parameter.model_validate(
                    {"parameter_id": name, "unit": unit(label), "status": state}
                )
                for name, label, state in entries
            ]
            archive = (await self.source.get_status()).archive_status
        return m.Capabilities(
            mode="replay" if isinstance(self.source, ReplaySession) else "simulator",
            operations=list(self.names),
            limits=m.Limits(),
            parameters=params,
            discovered=discovered,
            archive_status=archive,
        )

    async def _extended_capabilities(self) -> m.ExtendedCapabilities:
        """Extended capabilities with reason_code for each parameter — RecordingService only."""
        assert isinstance(self.source, RecordingService)
        discovered, entries = self.source.get_extended_parameters()
        params = [
            m.ExtendedParameter.model_validate(
                {
                    "parameter_id": name,
                    "unit": unit(label),
                    "status": status,
                    "reason_code": reason_code,
                }
            )
            for name, label, status, reason_code in entries
        ]
        archive = (await self.source.get_status()).archive_status
        return m.ExtendedCapabilities(
            mode="simulator",
            operations=list(self.names),
            limits=m.Limits(),
            parameters=params,
            discovered=discovered,
            archive_status=archive,
        )

    async def call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name not in self.names:
            raise PermissionError("forbidden")
        _, request, _, _ = m.TOOLS[name]
        data = request.model_validate(arguments)
        result = await self._dispatch(name, data)
        response = m.response_model(name, self.diagnostic_metadata)
        return response.model_validate(result).model_dump(mode="json")

    async def _dispatch(self, name: str, data: m.Model) -> m.Model:
        if name == "get_status":
            return await self._status()
        if name == "get_capabilities":
            if self.diagnostic_metadata and isinstance(self.source, RecordingService):
                return await self._extended_capabilities()
            return await self._capabilities()
        source = self.source
        if isinstance(source, RecordingService):
            if isinstance(data, m.Start):
                sid = await source.start_logging(data.profile_id)
                state, _ = source.control_result(sid)
                return m.Started.model_validate({"session_id": sid, "state": state})
            if isinstance(data, m.Configure):
                changes = tuple(
                    PollingOverride(
                        o.parameter_id,
                        o.enabled,
                        o.target_hz,
                        Priority(o.priority) if o.priority else None,
                    )
                    for o in data.overrides
                )
                admission = source.configure_logging(
                    data.session_id, int(data.expected_revision), changes
                )
                return m.Accepted(
                    accepted=admission.accepted, revision=str(admission.revision)
                )
            if name == "stop_logging" and isinstance(data, m.Session):
                state = await source.stop_logging(data.session_id)
                _, archive = source.control_result(data.session_id)
                return m.Stopped.model_validate(
                    {"state": state, "archive_status": archive}
                )
        if not isinstance(data, m.Session):
            raise PermissionError("forbidden")
        sid = data.session_id
        if isinstance(source, ReplaySession) and sid not in (
            self.public_id,
            source.session.session_id,
        ):
            raise ValueError("wrong_session")
        if isinstance(data, m.Samples):
            start = int(data.from_sequence)
            rows = (
                source.query_samples(
                    from_sequence=start,
                    parameter_id=data.parameter_id,
                    limit=data.limit,
                )
                if isinstance(source, ReplaySession)
                else source.query_samples(
                    sid,
                    from_sequence=start,
                    parameter_id=data.parameter_id,
                    limit=data.limit,
                )
            )
            return m.SamplePage(
                archive_status=rows.archive_status,
                next_key=decimal(rows.next_key),
                items=[sample(row) for row in rows.items],
            )
        if isinstance(data, m.Events):
            start = int(data.from_trigger_sequence)
            events = (
                source.get_events(
                    from_trigger_sequence=start,
                    parameter_id=data.parameter_id,
                    limit=data.limit,
                )
                if isinstance(source, ReplaySession)
                else source.get_events(
                    sid,
                    from_trigger_sequence=start,
                    parameter_id=data.parameter_id,
                    limit=data.limit,
                )
            )
            return m.EventPage(
                archive_status=events.archive_status,
                next_key=decimal(events.next_key),
                items=[event(row) for row in events.items],
            )
        if isinstance(data, m.Stats):
            lo, hi = int(data.from_sequence), int(data.to_sequence)
            if hi - lo >= 10000:
                raise ValueError("limit_exceeded")
            return statistics(
                source.get_stats(lo, hi)
                if isinstance(source, ReplaySession)
                else source.get_stats(sid, lo, hi)
            )
        raise PermissionError("forbidden")
