"""Hardware QA CLI orchestration."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from time import perf_counter
from typing import Any

from subaru_mcp.elm.driver import ElmDriver
from subaru_mcp.exceptions import TransportError, TransportTimeout
from subaru_mcp.hardware.config import HardwareConfig, Operation
from subaru_mcp.hardware.obd import (
    DiscoveryObservation,
    ObservedElmDriver,
    new_obd_section,
    run_obd,
)
from subaru_mcp.hardware.report import (
    fail,
    finalize_report,
    new_report,
    record_step,
    safe_error_code,
)
from subaru_mcp.hardware.ssm import build_ssm_client, new_ssm_section, run_ssm
from subaru_mcp.ssm.client import SsmClient
from subaru_mcp.transport.base import Transport
from subaru_mcp.transport.tcp import TcpTransport

RUN_DEADLINE_SECONDS = 60.0
_ADAPTER_COMMANDS = ("ATI", "ATE0", "ATL0", "ATS0")
_CANCEL_GRACE_SECONDS = 0.05


class _BudgetedTransport:
    """Delegate transport I/O and keep every close inside one deadline."""

    def __init__(self, transport: Transport, deadline: float) -> None:
        self._transport = transport
        self._deadline = deadline
        self._owner = asyncio.current_task()
        self.deadline_reached = False
        self._io_timeout_pending = False
        self.close_failures = 0
        self.close_timeouts = 0
        self.cleanup_interrupted = False

    def mark_cleanup_interrupted(self) -> None:
        self.cleanup_interrupted = True

    def observe_deadline(self, worker: asyncio.Task[None]) -> None:
        # Only the exchange timer can already be cancelling our private worker
        # before the supervisor sends its first cancellation. A second cancel
        # during TCP close prevents asyncio.timeout from converting the first.
        self._io_timeout_pending = (
            isinstance(self._transport, TcpTransport)
            and not self.connected
            and worker.cancelling() > 0
        )

    @property
    def connected(self) -> bool:
        return self._transport.connected

    @property
    def connection_generation(self) -> int | None:
        generation = getattr(self._transport, "connection_generation", None)
        return generation if isinstance(generation, int) else None

    def _check_owner(self) -> None:
        if self._owner is not None and self._owner.cancelling():
            raise asyncio.CancelledError

    def _check_budget(self) -> None:
        self._check_owner()
        # A ready stream can finish without ever yielding to the supervisor.
        # Unwind through the same phase-specific handlers as timer cancellation.
        if asyncio.get_running_loop().time() >= self._deadline:
            self.deadline_reached = True
            raise asyncio.CancelledError

    @contextmanager
    def _exchange(self) -> Iterator[None]:
        self._check_budget()
        try:
            yield
        except asyncio.CancelledError as cancelled:
            # A deadline may interrupt TCP cleanup *after* an I/O failure.
            # Let the normal phase handler record that failure. External
            # cancellation still takes priority in the owning supervisor.
            self._check_owner()
            if isinstance(cancelled.__cause__, TransportError):
                raise cancelled.__cause__ from None
            if self._io_timeout_pending:
                raise TransportTimeout("Exchange timed out") from None
            raise
        self._check_budget()

    async def connect(self) -> None:
        with self._exchange():
            await self._transport.connect()

    async def write(self, data: bytes) -> None:
        with self._exchange():
            await self._transport.write(data)

    async def read(self, max_bytes: int = 4096) -> bytes:
        with self._exchange():
            return await self._transport.read(max_bytes)

    async def close(self) -> None:
        timer = asyncio.timeout_at(self._deadline)
        try:
            async with timer:
                await self._transport.close()
        except TimeoutError:
            self.close_failures += 1
            if timer.expired():
                self.close_timeouts += 1
            raise
        except asyncio.CancelledError:
            self.close_failures += 1
            raise
        except Exception:
            self.close_failures += 1
            raise
        finally:
            if (
                isinstance(self._transport, TcpTransport)
                and self._transport.close_aborted
            ):
                self.mark_cleanup_interrupted()


@dataclass(frozen=True)
class _CleanupResult:
    failed: bool
    timed_out: bool
    cancelled: asyncio.CancelledError | None


def _has_partial_result(report: dict[str, Any]) -> bool:
    obd = report["obd"]
    if obd is not None:
        if any(candidate["value"] is not None for candidate in obd["candidates"]):
            return True
        if any(page["status"] == "ok" for page in obd["pages"]):
            return True
    ssm = report["ssm"]
    return ssm is not None and ssm["ssm_id"] is not None


async def _close_resources(
    transport: _BudgetedTransport,
    client: SsmClient | None,
    deadline: float,
) -> _CleanupResult:
    failed = False
    timed_out = False
    cancelled: asyncio.CancelledError | None = None
    if client is not None:
        timer = asyncio.timeout_at(deadline)
        try:
            async with timer:
                await client.close()
        except TimeoutError:
            failed = True
            if timer.expired():
                timed_out = True
        except asyncio.CancelledError as error:
            failed = True
            cancelled = error
        except Exception:  # noqa: BLE001 - preserve the primary error on cleanup
            failed = True
    try:
        await transport.close()
    except TimeoutError:
        failed = True
    except asyncio.CancelledError as error:
        failed = True
        if cancelled is None:
            cancelled = error
    except Exception:  # noqa: BLE001 - preserve the primary error on cleanup
        failed = True
    if transport.close_failures:
        failed = True
    if transport.close_timeouts:
        timed_out = True
    if transport.cleanup_interrupted:
        failed = True
    return _CleanupResult(
        failed=failed,
        timed_out=timed_out,
        cancelled=cancelled,
    )


def _apply_cleanup(
    report: dict[str, Any],
    cleanup_error: str | None,
    *,
    timed_out: bool,
) -> None:
    report["cleanup_error"] = cleanup_error
    if cleanup_error is None:
        return
    if report["status"] == "ok" or report["error_code"] is None:
        report["status"] = "error"
        report["last_phase"] = "close"
        report["error_code"] = "operation_timeout" if timed_out else "cleanup_failed"


async def _initialize_adapter(
    config: HardwareConfig,
    driver: ElmDriver,
    report: dict[str, Any],
) -> bool:
    for command in _ADAPTER_COMMANDS:
        report["last_phase"] = command
        started = perf_counter()
        try:
            response = await driver.command(command)
        except asyncio.CancelledError:
            record_step(
                report,
                command,
                command=command,
                started=started,
                error_code="operation_timeout",
            )
            raise
        except Exception as error:  # noqa: BLE001 - map every command failure safely
            code = safe_error_code(error)
            record_step(
                report,
                command,
                command=command,
                started=started,
                error_code=code,
            )
            fail(
                report,
                status="error",
                phase=command,
                error_code=code,
            )
            return False
        if command == "ATI":
            if "\n".join(response) != config.probe.adapter:
                record_step(
                    report,
                    command,
                    command=command,
                    started=started,
                    error_code="adapter_mismatch",
                )
                fail(
                    report,
                    status="error",
                    phase=command,
                    error_code="adapter_mismatch",
                )
                return False
        elif response != ("OK",):
            record_step(
                report,
                command,
                command=command,
                started=started,
                error_code="adapter_not_ok",
            )
            fail(
                report,
                status="error",
                phase=command,
                error_code="adapter_not_ok",
            )
            return False
        record_step(
            report,
            command,
            command=command,
            started=started,
        )
    return True


async def _run_connected(
    config: HardwareConfig,
    transport: _BudgetedTransport,
    report: dict[str, Any],
    resources: dict[str, SsmClient | None],
    observation: DiscoveryObservation,
) -> None:
    report["last_phase"] = "connect"
    try:
        await transport.connect()
    except Exception as error:  # noqa: BLE001 - map every connect failure safely
        fail(
            report,
            status="error",
            phase="connect",
            error_code=safe_error_code(error),
        )
        return

    driver = ObservedElmDriver(
        transport,
        timeout=config.timeout,
        observation=observation,
    )
    if not await _initialize_adapter(config, driver, report):
        return

    if config.operation is Operation.SSM_ID:
        report["last_phase"] = "ssm_setup"
        try:
            client = build_ssm_client(driver, config.probe.protocol)
        except Exception as error:  # noqa: BLE001 - map every setup failure safely
            fail(
                report,
                status="error",
                phase="ssm_setup",
                error_code=safe_error_code(error),
            )
            return
        resources["client"] = client
        await run_ssm(config, client, report)
    else:
        await run_obd(config, driver, report, observation)


def _consume_worker_exception(worker: asyncio.Task[None]) -> None:
    if worker.done() and not worker.cancelled():
        worker.exception()


async def _force_stop_worker(
    worker: asyncio.Task[None],
    external_cancel: list[asyncio.CancelledError],
) -> bool:
    """Cancel the worker, then repeat cancellation until it has finished."""
    loop = asyncio.get_running_loop()
    worker.cancel()
    grace_deadline = loop.time() + _CANCEL_GRACE_SECONDS
    forced = False
    while not worker.done():
        remaining = grace_deadline - loop.time()
        if remaining <= 0:
            forced = True
            worker.cancel()
            grace_deadline = loop.time() + _CANCEL_GRACE_SECONDS
            remaining = _CANCEL_GRACE_SECONDS
        try:
            await asyncio.wait({worker}, timeout=remaining)
        except asyncio.CancelledError as error:
            external_cancel.append(error)
            worker.cancel()
            grace_deadline = loop.time() + _CANCEL_GRACE_SECONDS
    return forced


async def _supervise_connected(
    config: HardwareConfig,
    transport: _BudgetedTransport,
    report: dict[str, Any],
    resources: dict[str, SsmClient | None],
    observation: DiscoveryObservation,
    deadline: float,
) -> None:
    """Run the exchange in a child task while retaining deadline ownership."""
    worker = asyncio.create_task(
        _run_connected(config, transport, report, resources, observation)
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


async def run_operation(
    config: HardwareConfig,
    transport: Transport,
    *,
    overall_timeout: float = RUN_DEADLINE_SECONDS,
) -> dict[str, Any]:
    report, started = new_report(config)
    if config.operation is Operation.SSM_ID:
        report["ssm"] = new_ssm_section(config.confirm_ssm)
    else:
        report["obd"] = new_obd_section(config.operation)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + overall_timeout
    guarded = _BudgetedTransport(transport, deadline)
    observation = DiscoveryObservation()
    resources: dict[str, SsmClient | None] = {"client": None}
    cancelled: asyncio.CancelledError | None = None
    cleanup_result = _CleanupResult(failed=False, timed_out=False, cancelled=None)

    try:
        try:
            await _supervise_connected(
                config,
                guarded,
                report,
                resources,
                observation,
                deadline,
            )
        except asyncio.CancelledError as error:
            cancelled = error
        except TimeoutError:
            if report["error_code"] is None:
                fail(
                    report,
                    status=("partial" if _has_partial_result(report) else "error"),
                    phase=report["last_phase"],
                    error_code="operation_timeout",
                )
        except Exception as error:  # noqa: BLE001 - no traceback or raw text may escape
            if report["error_code"] is None:
                fail(
                    report,
                    status=("partial" if _has_partial_result(report) else "error"),
                    phase=report["last_phase"],
                    error_code=safe_error_code(error),
                )
    finally:
        cleanup_result = await _close_resources(
            guarded,
            resources["client"],
            deadline,
        )

    if cleanup_result.cancelled is not None and cancelled is None:
        cancelled = cleanup_result.cancelled
    if cancelled is not None:
        raise cancelled
    # Even a synchronous close can cross the deadline before timeout_at runs.
    # Do not replace an earlier failure or penalize prompt release after timeout.
    if report["status"] == "ok" and loop.time() >= deadline:
        cleanup_result = _CleanupResult(failed=True, timed_out=True, cancelled=None)
    cleanup_error = "cleanup_failed" if cleanup_result.failed else None
    _apply_cleanup(
        report,
        cleanup_error,
        timed_out=cleanup_result.timed_out,
    )
    return finalize_report(report, started)
