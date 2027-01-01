"""The product group path, repeated, reported without raw identifiers."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from contextlib import suppress
from datetime import UTC, datetime
from statistics import median
from time import perf_counter
from typing import Any

from subaru_mcp.elm.driver import ElmCommandRejected, ElmDriver
from subaru_mcp.hardware_qa02.catalog import GROUP_BY_ID
from subaru_mcp.hardware_qa03a.identity import summarize_identity
from subaru_mcp.hardware_qa03b.config import GroupConfig
from subaru_mcp.registry.model import ParameterDefinition, ParameterRegistry
from subaru_mcp.ssm.can import GroupReadResult, SsmCanTransport, parse_can_response
from subaru_mcp.ssm.codec import EcuIdentity, decode_init
from subaru_mcp.ssm.group import SsmGroupReadPolicy
from subaru_mcp.ssm.policy import SsmReadPolicy
from subaru_mcp.ssm.transport import SsmElmSession
from subaru_mcp.ssm.values import GroupValueError, assemble, expand_addresses

SCHEMA = "qa03b/v2"
ADAPTER_COMMANDS = ("ATE0", "ATL0", "ATS0")
GROUP_PERIODS_MS: dict[int, int] = {2: 300, 3: 300, 4: 450}
STATUS_OK = "ok"
STATUS_ERROR = "error"

TransportFactory = Callable[[], Any]


class ProbeError(Exception):
    """The adapter or the ECU did not answer the preliminary exchange."""


def period_for(size: int) -> int:
    """The smallest period the size of the group allows."""
    if type(size) is not int or size not in GROUP_PERIODS_MS:
        raise ValueError("Invalid group size")
    return GROUP_PERIODS_MS[size]


def definitions_for(parameter_ids: Sequence[str]) -> tuple[ParameterDefinition, ...]:
    """Only catalogued parameters may be read; order follows the request.

    The command line carries identities, never addresses: a caller cannot reach a
    byte that the catalogue has not approved, and cannot widen a parameter by
    asking for a neighbouring address.
    """
    selected: list[ParameterDefinition] = []
    for parameter_id in parameter_ids:
        item = GROUP_BY_ID.get(parameter_id)
        if item is None:
            raise ProbeError("Parameter is outside the trusted catalog")
        selected.append(item)
    return tuple(selected)


def build_group_policy(
    identity: EcuIdentity,
    definitions: Sequence[ParameterDefinition],
    wire_addresses: Sequence[int],
) -> SsmGroupReadPolicy:
    """Bind the trusted catalog to the identity the ECU reported."""
    registry = ParameterRegistry(tuple(definitions))
    read_policy = SsmReadPolicy(registry, identity.ssm_id, identity.rom_id)
    return SsmGroupReadPolicy(read_policy, frozenset({tuple(wire_addresses)}))


def new_report(config: GroupConfig) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "stage": "group-read-product-path",
        "started_utc": None,
        "ended_utc": None,
        "elapsed_ms": None,
        "status": None,
        "error_code": None,
        "addresses": None,
        "parameters": None,
        "repeat": config.repeat,
        "period_ms": None,
        "identity": None,
        "identity_error": None,
        "samples": None,
        "summary": None,
        "notes": [],
        "timings_requested": config.timings,
    }


def _now() -> datetime:
    return datetime.now(UTC)


def _fail(report: dict[str, Any], started: datetime, code: str) -> dict[str, Any]:
    report["status"] = STATUS_ERROR
    report["error_code"] = code
    report["ended_utc"] = _now().isoformat()
    report["elapsed_ms"] = round((_now() - started).total_seconds() * 1000.0, 1)
    return report


CONNECT_ATTEMPTS = 5
CONNECT_BACKOFF_S = 0.2


async def _open_driver(config: GroupConfig, factory: TransportFactory) -> ElmDriver:
    """A serial-to-WiFi bridge needs a moment before it answers again.

    The first connection is closed on purpose once the identity is known, so the
    second one may meet a socket that is not accepting yet: the whole handshake,
    not only the connection, is retried, and never a diagnostic request.
    """
    last: BaseException | None = None
    for attempt in range(CONNECT_ATTEMPTS):
        transport = factory()
        try:
            await transport.connect()
            driver = ElmDriver(transport, timeout=config.timeout)
            for command in ADAPTER_COMMANDS:
                if await driver.command(command) != ("OK",):
                    raise ProbeError("Adapter did not acknowledge")
            return driver
        except (Exception, asyncio.CancelledError) as error:  # noqa: BLE001
            last = error
            with suppress(Exception):
                await transport.close()
            if attempt + 1 == CONNECT_ATTEMPTS:
                break
            await asyncio.sleep(CONNECT_BACKOFF_S)
    raise ProbeError("Adapter did not accept a connection") from last


async def _probe(
    config: GroupConfig, factory: TransportFactory
) -> tuple[EcuIdentity, dict[str, object]]:
    """Read the identity once, then release the adapter for the product path."""
    driver = await _open_driver(config, factory)
    session = SsmElmSession(driver)
    try:
        await session.configure_can()
        lines = await driver.ssm_can_initialize(_owner=session._owner)
        identity = decode_init(parse_can_response(lines), is_can=True)
        summary = summarize_identity(lines).as_dict()
    finally:
        await session.close()
    return identity, summary


def _sample(
    result: GroupReadResult,
    definitions: Sequence[ParameterDefinition],
) -> dict[str, Any]:
    assembled: list[dict[str, object]] | None = None
    if result.values is not None:
        try:
            assembled = [
                value.as_dict()
                for value in assemble(definitions, result.addresses, result.values)
            ]
        except GroupValueError:
            assembled = None
    return {
        "status": result.status.value,
        "latency_ms": None
        if result.latency_ms is None
        else round(result.latency_ms, 1),
        "frames_sent": result.frames_sent,
        "outcomes": list(result.outcomes),
        "values": None
        if result.values is None
        else [f"0x{v:02X}" for v in result.values],
        "assembled": assembled,
        "restored": result.restored,
        # Frame-level view of the exchange and of the pause before it: what a
        # series failure has to be explained with.
        "timings": [[label, value] for label, value in result.timings],
        "started_ms": None,
        "exchange_end_ms": None,
        "gap_ms": None,
    }


def summarize(samples: Sequence[dict[str, Any]], period_ms: int) -> dict[str, Any]:
    """Latency against the declared period; no sample is dropped from the count."""
    degraded = [s for s in samples if s["status"] != STATUS_OK]
    timings = [s["latency_ms"] for s in samples if s["latency_ms"] is not None]
    overruns = [value for value in timings if value > period_ms]
    return {
        "count": len(samples),
        "ok": len(samples) - len(degraded),
        "failed": len(degraded),
        "first_failure": None if not degraded else degraded[0]["status"],
        "min_ms": None if not timings else min(timings),
        "median_ms": None if not timings else round(median(timings), 1),
        "max_ms": None if not timings else max(timings),
        "period_ms": period_ms,
        "overruns": len(overruns),
        "period_respected": not overruns,
    }


async def run(config: GroupConfig, factory: TransportFactory) -> dict[str, Any]:
    report = new_report(config)
    started = _now()
    started_at = perf_counter()
    report["started_utc"] = started.isoformat()
    transport: SsmCanTransport | None = None
    try:
        identity, summary = await _probe(config, factory)
    except (Exception, asyncio.CancelledError):  # noqa: BLE001 - fixed code
        return _fail(report, started, "identity_unavailable")
    report["identity"] = summary
    try:
        definitions = definitions_for(config.parameters)
    except (ProbeError, ValueError):
        return _fail(report, started, "parameter_outside_catalog")
    try:
        wire_addresses = expand_addresses(definitions)
    except GroupValueError:
        return _fail(report, started, "group_size_invalid")
    report["addresses"] = [f"0x{address:06X}" for address in wire_addresses]
    report["parameters"] = [
        {
            "id": item.id,
            "address": f"0x{item.address:06X}",
            "byte_length": item.byte_length,
            "capability": None
            if item.capability is None
            else {
                "byte_index": item.capability.byte_index,
                "bit": item.capability.bit,
            },
        }
        for item in definitions
    ]
    try:
        policy = build_group_policy(identity, definitions, wire_addresses)
    except (ProbeError, ValueError):
        # The catalogue accepted these entries already, so this is a binding
        # failure, not a membership one: name it separately.
        return _fail(report, started, "policy_unavailable")
    # A parameter whose capability bit the ECU did not set is refused here, by
    # name, before the group request: the grant rule is "no bit, no read". The
    # identity probe has already happened (nine commands up to 0xAA) because the
    # bits cannot be known without it; no 0xA8 group frame is ever sent.
    if not policy.permits(identity, wire_addresses):
        return _fail(report, started, "parameter_not_supported")

    period_ms = period_for(len(wire_addresses))
    report["period_ms"] = period_ms
    samples: list[dict[str, Any]] = []
    try:
        driver = await _open_driver(config, factory)
        transport = SsmCanTransport(SsmElmSession(driver, group_policy=policy))
        await transport.initialize()
        previous_end: float | None = None
        for index in range(config.repeat):
            if index:
                await asyncio.sleep(period_ms / 1000.0)
            started_at_ms = (perf_counter() - started_at) * 1000.0
            try:
                result = await transport.read_group(wire_addresses)
            except ElmCommandRejected:
                # The grant was checked before the driver was opened, so what
                # remains is the adapter or the block rejecting the exchange. The
                # note keeps the QA-03B name so old reports stay comparable.
                report["notes"].append("group_not_permitted")
                report["status"] = STATUS_ERROR
                report["error_code"] = "group_not_permitted"
                break
            sample = _sample(result, definitions)
            sample["started_ms"] = round(started_at_ms, 1)
            sample["exchange_end_ms"] = round((perf_counter() - started_at) * 1000.0, 1)
            if previous_end is not None:
                sample["gap_ms"] = round(started_at_ms - previous_end, 1)
            previous_end = sample["exchange_end_ms"]
            samples.append(sample)
            if not result.ok:
                # No fallback and no retry: one refusal ends the run.
                report["notes"].append("stopped_after_failure")
                break
            if not result.restored:
                # The adapter kept the manual framing, so the session is gone.
                report["notes"].append("stopped_after_failed_restore")
                break
    except (Exception, asyncio.CancelledError):  # noqa: BLE001 - fixed code
        if not samples:
            return _fail(report, started, "group_path_failed")
        report["notes"].append("stopped_after_error")
    finally:
        if transport is not None:
            try:
                await transport.close()
            except (Exception, asyncio.CancelledError) as error:  # noqa: BLE001
                report["notes"].append(type(error).__name__)
    report["samples"] = samples
    report["summary"] = summarize(samples, period_ms)
    if report["status"] is None:
        report["status"] = (
            STATUS_OK if samples and report["summary"]["failed"] == 0 else STATUS_ERROR
        )
    report["ended_utc"] = _now().isoformat()
    report["elapsed_ms"] = round(((perf_counter() - started_at) * 1000.0), 1)
    return report


def status_ok(report: dict[str, Any]) -> bool:
    summary = report["summary"]
    return bool(
        report["status"] == STATUS_OK
        and summary is not None
        and summary["ok"] == report["repeat"]
    )
