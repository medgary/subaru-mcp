"""Asynchronous Hardware QA-02 read-only session and sampling loop."""

from __future__ import annotations

import asyncio
import math
from typing import Any

from subaru_mcp.elm.driver import ElmDriver
from subaru_mcp.exceptions import TransportError

# Reuse the accepted QA-01 deadline, forced-close and cleanup machinery
# unchanged. QA-02 owns only its fixed plan, sampling loop and report.
from subaru_mcp.hardware.runner import (
    _BudgetedTransport,
    _CleanupResult,
    _close_resources,
    _consume_worker_exception,
    _force_stop_worker,
)
from subaru_mcp.hardware_qa02.catalog import (
    TRUSTED_BY_ID,
    CatalogError,
    convert_value,
    validate_definition_set,
)
from subaru_mcp.hardware_qa02.clock import Clock, RealClock
from subaru_mcp.hardware_qa02.config import HardwareQa02Config
from subaru_mcp.hardware_qa02.profiles import PROFILE_BY_OPERATION, sample_positions
from subaru_mcp.hardware_qa02.report import (
    DEADLINE_SECONDS,
    finalize_report,
    has_success,
    mark_failure,
    new_report,
    pending_samples,
    safe_error_code,
)
from subaru_mcp.registry.capability import CapabilityStatus
from subaru_mcp.registry.model import ParameterDefinition
from subaru_mcp.registry.ssm_resolver import resolve_ssm
from subaru_mcp.ssm.client import SsmClient, SsmReading
from subaru_mcp.ssm.codec import EcuIdentity, SsmCodecError, decode_read
from subaru_mcp.ssm.factory import create_ssm_transport
from subaru_mcp.transport.base import Transport
from subaru_mcp.transport.tcp import TcpTransport

_ADAPTER_COMMANDS = ("ATI", "ATE0", "ATL0", "ATS0")
_CLOCK_GUARD_SECONDS = 1e-9


class _SessionTransport(_BudgetedTransport):
    """Distinguish a failed exchange from expiry during its emergency close."""

    close_started: float | None = None

    async def close(self) -> None:
        if self.close_started is None:
            # TCP closes on EOF before ElmDriver calls close again. A ready
            # wait_closed may finish late without delivering cancellation.
            times = (
                self._transport.failure_close_times
                if isinstance(self._transport, TcpTransport)
                else None
            )
            if times is None:
                self.close_started = asyncio.get_running_loop().time()
            else:
                self.close_started, finished = times
                if finished >= self._deadline:
                    self.close_failures += 1
                    self.close_timeouts += 1
        await super().close()


def _unique_plan_definitions(
    config: HardwareQa02Config,
) -> tuple[ParameterDefinition, ...]:
    seen: set[str] = set()
    selected: list[ParameterDefinition] = []
    for identifier in config.profile.ids:
        if identifier not in seen:
            seen.add(identifier)
            selected.append(TRUSTED_BY_ID[identifier])
    return validate_definition_set(selected)


def _policy_matches_profile(
    config: HardwareQa02Config,
) -> bool:
    expected = _unique_plan_definitions(config)
    registry = config.policy.registry
    if tuple(registry.definitions()) != expected:
        return False
    identity = config.reference.identity
    return (
        config.policy.ssm_id == identity.ssm_id
        and config.policy.rom_id == identity.rom_id
    )


def _authorization_error(
    definition: ParameterDefinition,
    *,
    client: SsmClient,
    identity: EcuIdentity,
    config: HardwareQa02Config,
) -> str | None:
    try:
        validate_definition_set((definition,))
    except CatalogError:
        return "permission_denied"
    if not _policy_matches_profile(config):
        return "permission_denied"
    resolved = resolve_ssm(definition, identity)
    if resolved.status is CapabilityStatus.UNKNOWN:
        return "capability_unknown"
    if resolved.status is CapabilityStatus.UNSUPPORTED:
        return "capability_unsupported"
    if definition not in config.policy.resolve(identity):
        return "permission_denied"
    capability = definition.capability
    if capability is None:
        return "capability_unknown"
    try:
        if not client.supports(capability.byte_index, capability.bit):
            return "capability_unsupported"
        client.require_definition(definition)
    except PermissionError:
        return "permission_denied"
    except Exception as error:  # noqa: BLE001 - map authorization failures safely
        return safe_error_code(error, phase="authorize")
    return None


async def _initialize_adapter(
    config: HardwareQa02Config,
    driver: ElmDriver,
    report: dict[str, Any],
) -> bool:
    for command in _ADAPTER_COMMANDS:
        report["last_phase"] = "adapter"
        try:
            response = await driver.command(command)
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001 - no raw text may escape
            mark_failure(
                report,
                phase="adapter",
                error_code=safe_error_code(error, phase="adapter"),
            )
            return False
        if command == "ATI":
            if "\n".join(response) != config.probe.adapter:
                report["checks"]["adapter_match"] = False
                mark_failure(
                    report,
                    phase="adapter",
                    error_code="adapter_mismatch",
                )
                return False
            report["checks"]["adapter_match"] = True
        elif response != ("OK",):
            mark_failure(
                report,
                phase="adapter",
                error_code="adapter_not_ok",
            )
            return False
    return True


def _valid_identity(identity: EcuIdentity) -> bool:
    return (
        isinstance(identity, EcuIdentity)
        and type(identity.ssm_id) is bytes
        and len(identity.ssm_id) == 3
        and type(identity.rom_id) is bytes
        and len(identity.rom_id) == 5
        and type(identity.capabilities) is bytes
    )


def _identity_error(
    config: HardwareQa02Config,
    identity: EcuIdentity,
    report: dict[str, Any],
) -> str | None:
    reference = config.reference.identity
    ssm_match = identity.ssm_id == reference.ssm_id
    rom_match = identity.rom_id == reference.rom_id
    capabilities_match = identity.capabilities == reference.capabilities
    report["checks"]["ssm_id_match"] = ssm_match
    report["checks"]["rom_id_match"] = rom_match
    report["checks"]["capabilities_match"] = capabilities_match
    if ssm_match and rom_match and capabilities_match:
        return None
    if not ssm_match or not rom_match:
        return "identity_mismatch"
    return "capabilities_mismatch"


def _validated_raw(reading: SsmReading, definition: ParameterDefinition) -> int:
    if not isinstance(reading, SsmReading) or reading.address != definition.address:
        raise SsmCodecError("Invalid SSM reading address")
    if type(reading.raw) is not bytes or type(reading.value) is not int:
        raise SsmCodecError("Invalid SSM reading")
    raw = decode_read(reading.raw, count=1)
    if len(raw) != 1 or raw[0] != reading.value or not 0 <= reading.value <= 255:
        raise SsmCodecError("Invalid SSM reading value")
    return reading.value


def _finish_error_sample(
    sample: dict[str, Any],
    *,
    started_monotonic: float,
    started: float,
    ended: float,
    error_code: str,
) -> None:
    sample["status"] = "error"
    sample["raw_u8"] = None
    sample["value"] = None
    sample["measured_utc"] = None
    sample["start_offset_ms"] = max(0.0, (started - started_monotonic) * 1000.0)
    sample["end_offset_ms"] = max(0.0, (ended - started_monotonic) * 1000.0)
    sample["elapsed_ms"] = max(0.0, (ended - started) * 1000.0)
    sample["error_code"] = error_code


def _finish_success_sample(
    sample: dict[str, Any],
    *,
    clock: Clock,
    started_monotonic: float,
    started: float,
    ended: float,
    raw: int,
    value: float,
) -> None:
    sample["status"] = "ok"
    sample["raw_u8"] = raw
    sample["value"] = value
    sample["measured_utc"] = clock.utc_now()
    sample["start_offset_ms"] = max(0.0, (started - started_monotonic) * 1000.0)
    sample["end_offset_ms"] = max(0.0, (ended - started_monotonic) * 1000.0)
    sample["elapsed_ms"] = max(0.0, (ended - started) * 1000.0)
    sample["error_code"] = None


async def _run_connected(
    config: HardwareQa02Config,
    transport: _SessionTransport,
    report: dict[str, Any],
    resources: dict[str, SsmClient | None],
    deadline: float,
    clock: Clock,
    started_monotonic: float,
) -> None:
    loop = asyncio.get_running_loop()
    report["last_phase"] = "connect"
    try:
        await transport.connect()
    except asyncio.CancelledError:
        raise
    except Exception as error:  # noqa: BLE001 - no raw text may escape
        mark_failure(
            report,
            phase="connect",
            error_code=safe_error_code(error, phase="connect"),
        )
        return

    driver = ElmDriver(transport, timeout=config.timeout)
    if not await _initialize_adapter(config, driver, report):
        return

    report["last_phase"] = "ssm_setup"
    try:
        selected = create_ssm_transport(
            driver,
            {
                "code": config.probe.protocol.code,
                "automatic": config.probe.protocol.automatic,
                "family": config.probe.protocol.family,
            },
            policy=config.policy,
        )
        client = SsmClient(selected)
    except asyncio.CancelledError:
        raise
    except Exception as error:  # noqa: BLE001 - map setup failures safely
        mark_failure(
            report,
            phase="ssm_setup",
            error_code=safe_error_code(error, phase="ssm_setup"),
        )
        return
    resources["client"] = client

    report["last_phase"] = "ssm_initialize"
    try:
        identity = await client.initialize()
    except asyncio.CancelledError:
        raise
    except Exception as error:  # noqa: BLE001 - map initialization failures safely
        mark_failure(
            report,
            phase="ssm_initialize",
            error_code=safe_error_code(error, phase="ssm_initialize"),
        )
        return
    if not _valid_identity(identity):
        mark_failure(
            report,
            phase="ssm_initialize",
            error_code="protocol_error",
        )
        return

    report["last_phase"] = "identity_check"
    identity_error = _identity_error(config, identity, report)
    if identity_error is not None:
        mark_failure(
            report,
            phase="identity_check",
            error_code=identity_error,
        )
        return

    report["last_phase"] = "authorize"
    try:
        planned_definitions = _unique_plan_definitions(config)
    except Exception:  # noqa: BLE001 - invalid local catalog is denied
        report["checks"]["plan_authorized"] = False
        mark_failure(report, phase="authorize", error_code="permission_denied")
        return
    for definition in planned_definitions:
        code = _authorization_error(
            definition,
            client=client,
            identity=identity,
            config=config,
        )
        if code is not None:
            report["checks"]["plan_authorized"] = False
            mark_failure(report, phase="authorize", error_code=code)
            return
    report["checks"]["plan_authorized"] = True

    profile = PROFILE_BY_OPERATION[config.operation]
    positions = sample_positions(profile)
    pending = pending_samples(profile)
    interval_s = profile.interval_ms / 1000.0
    previous_start: float | None = None
    previous_end: float | None = None
    for index, (_, _, identifier) in enumerate(positions):
        if index:
            report["last_phase"] = "wait"
            if previous_start is None or previous_end is None:
                raise RuntimeError("Missing sampling state")
            interval_target = previous_start + interval_s
            earliest = max(previous_end, interval_target)
            if interval_s > 0 and interval_target >= previous_end:
                earliest += _CLOCK_GUARD_SECONDS
            while (now := clock.monotonic()) < earliest:
                if loop.time() >= deadline:
                    raise TimeoutError
                await clock.sleep(earliest - now)
            if loop.time() >= deadline:
                raise TimeoutError

        report["last_phase"] = "authorize"
        # A report is an output, never a source of addresses or repetitions.
        samples = report["samples"]
        if (
            config.profile != profile
            or len(samples) != len(positions)
            or samples[index:] != pending[index:]
        ):
            report["samples"] = samples[:index] + pending[index:]
            report["checks"]["plan_authorized"] = False
            mark_failure(report, phase="authorize", error_code="permission_denied")
            return
        sample = samples[index]
        definition = TRUSTED_BY_ID[identifier]
        code = _authorization_error(
            definition,
            client=client,
            identity=identity,
            config=config,
        )
        if code is not None:
            report["checks"]["plan_authorized"] = False
            mark_failure(report, phase="authorize", error_code=code)
            return
        if loop.time() >= deadline:
            raise TimeoutError

        report["last_phase"] = "read"
        started = clock.monotonic()
        sample["started_utc"] = clock.utc_now()
        sample["start_offset_ms"] = max(0.0, (started - started_monotonic) * 1000.0)
        try:
            reading = await client.read_address(definition.address)
        except asyncio.CancelledError:
            if loop.time() >= deadline:
                ended = clock.monotonic()
                _finish_error_sample(
                    sample,
                    started_monotonic=started_monotonic,
                    started=started,
                    ended=ended,
                    error_code="operation_timeout",
                )
                mark_failure(
                    report,
                    phase="read",
                    error_code="operation_timeout",
                )
            raise
        except Exception as error:
            ended = clock.monotonic()
            # ElmDriver re-raises the original exception only after close.
            failed_at = transport.close_started
            # TCP can also close internally before ElmDriver sees the failure.
            interrupted_tcp_close = transport.cleanup_interrupted and isinstance(
                error, TransportError
            )
            if (
                not interrupted_tcp_close
                and (loop.time() if failed_at is None else failed_at) >= deadline
            ):
                code = "operation_timeout"
            else:
                code = safe_error_code(error, phase="read")
            _finish_error_sample(
                sample,
                started_monotonic=started_monotonic,
                started=started,
                ended=ended,
                error_code=code,
            )
            mark_failure(report, phase="read", error_code=code)
            if loop.time() >= deadline:
                raise TimeoutError from error
            return

        if loop.time() >= deadline:
            ended = clock.monotonic()
            _finish_error_sample(
                sample,
                started_monotonic=started_monotonic,
                started=started,
                ended=ended,
                error_code="operation_timeout",
            )
            mark_failure(report, phase="read", error_code="operation_timeout")
            raise TimeoutError

        try:
            raw_value = _validated_raw(reading, definition)
        except Exception as error:
            ended = clock.monotonic()
            code = (
                "operation_timeout"
                if loop.time() >= deadline
                else safe_error_code(error, phase="read")
            )
            _finish_error_sample(
                sample,
                started_monotonic=started_monotonic,
                started=started,
                ended=ended,
                error_code=code,
            )
            mark_failure(report, phase="read", error_code=code)
            if loop.time() >= deadline:
                raise TimeoutError from error
            return

        report["last_phase"] = "convert"
        try:
            value = float(convert_value(definition, raw_value))
            if not math.isfinite(value):
                raise ValueError("Non-finite converted value")
        except Exception as error:
            ended = clock.monotonic()
            code = (
                "operation_timeout"
                if loop.time() >= deadline
                else safe_error_code(error, phase="convert")
            )
            _finish_error_sample(
                sample,
                started_monotonic=started_monotonic,
                started=started,
                ended=ended,
                error_code=code,
            )
            mark_failure(report, phase="convert", error_code=code)
            if loop.time() >= deadline:
                raise TimeoutError from error
            return

        if loop.time() >= deadline:
            ended = clock.monotonic()
            _finish_error_sample(
                sample,
                started_monotonic=started_monotonic,
                started=started,
                ended=ended,
                error_code="operation_timeout",
            )
            mark_failure(report, phase="convert", error_code="operation_timeout")
            raise TimeoutError

        ended = clock.monotonic()
        _finish_success_sample(
            sample,
            clock=clock,
            started_monotonic=started_monotonic,
            started=started,
            ended=ended,
            raw=raw_value,
            value=value,
        )
        previous_start = started
        previous_end = ended

    report["status"] = "ok"
    report["error_code"] = None
    report["last_phase"] = "complete"


async def _supervise_connected(
    config: HardwareQa02Config,
    transport: _SessionTransport,
    report: dict[str, Any],
    resources: dict[str, SsmClient | None],
    deadline: float,
    clock: Clock,
    started_monotonic: float,
) -> None:
    worker = asyncio.create_task(
        _run_connected(
            config,
            transport,
            report,
            resources,
            deadline,
            clock,
            started_monotonic,
        )
    )
    external_cancel: list[asyncio.CancelledError] = []
    deadline_reached = False
    forced = False
    while not worker.done():
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            deadline_reached = True
            transport.observe_deadline(worker)
            break
        try:
            await asyncio.wait({worker}, timeout=remaining)
        except asyncio.CancelledError as error:
            external_cancel.append(error)
            break
    if not worker.done():
        forced = await _force_stop_worker(worker, external_cancel)
    if forced:
        transport.mark_cleanup_interrupted()
    if external_cancel:
        _consume_worker_exception(worker)
        raise external_cancel[0]
    if deadline_reached or transport.deadline_reached:
        _consume_worker_exception(worker)
        raise TimeoutError
    if worker.cancelled():
        raise asyncio.CancelledError
    worker_error = worker.exception()
    if worker_error is not None:
        raise worker_error


def _apply_cleanup(
    report: dict[str, Any],
    cleanup: _CleanupResult,
    *,
    loop_expired: bool,
) -> None:
    if not cleanup.failed:
        if loop_expired and report["status"] == "ok":
            cleanup = _CleanupResult(failed=True, timed_out=True, cancelled=None)
        else:
            if report["status"] == "ok":
                report["last_phase"] = "complete"
            report["cleanup_error"] = None
            return
    report["cleanup_error"] = "cleanup_failed"
    if report["error_code"] is not None:
        return
    report["last_phase"] = "close"
    report["error_code"] = (
        "operation_timeout" if cleanup.timed_out else "cleanup_failed"
    )
    report["status"] = "partial" if has_success(report) else "error"


async def run_operation(
    config: HardwareQa02Config,
    transport: Transport,
    *,
    overall_timeout: float = DEADLINE_SECONDS,
    clock: Clock | None = None,
) -> dict[str, Any]:
    selected_clock = RealClock() if clock is None else clock
    report, started_monotonic = new_report(config, clock=selected_clock)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + overall_timeout
    guarded = _SessionTransport(transport, deadline)
    resources: dict[str, SsmClient | None] = {"client": None}
    cancelled: asyncio.CancelledError | None = None
    cleanup = _CleanupResult(failed=False, timed_out=False, cancelled=None)
    try:
        try:
            await _supervise_connected(
                config,
                guarded,
                report,
                resources,
                deadline,
                selected_clock,
                started_monotonic,
            )
        except asyncio.CancelledError as error:
            cancelled = error
        except TimeoutError:
            if report["error_code"] is None:
                mark_failure(
                    report,
                    phase=report["last_phase"],
                    error_code="operation_timeout",
                )
        except Exception as error:  # noqa: BLE001 - no raw text may escape
            if report["error_code"] is None:
                mark_failure(
                    report,
                    phase=report["last_phase"],
                    error_code=safe_error_code(error, phase=report["last_phase"]),
                )
    finally:
        cleanup = await _close_resources(
            guarded,
            resources["client"],
            deadline,
        )
    if cleanup.cancelled is not None and cancelled is None:
        cancelled = cleanup.cancelled
    if cancelled is not None:
        raise cancelled
    loop_expired = loop.time() >= deadline
    _apply_cleanup(report, cleanup, loop_expired=loop_expired)
    return finalize_report(
        report,
        clock=selected_clock,
        started_monotonic=started_monotonic,
        ended_monotonic=selected_clock.monotonic(),
    )
