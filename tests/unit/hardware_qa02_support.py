"""Synthetic fixtures and deterministic transport for Hardware QA-02 tests."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import secrets
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from subaru_mcp.hardware.config import ProbeEvidence, ProbeProtocol
from subaru_mcp.hardware_qa02.catalog import registry_for_ids
from subaru_mcp.hardware_qa02.config import HardwareQa02Config, ReferenceReport
from subaru_mcp.hardware_qa02.profiles import PROFILE_BY_OPERATION, Profile
from subaru_mcp.ssm.codec import EcuIdentity
from subaru_mcp.ssm.policy import SsmReadPolicy
from subaru_mcp.transport.base import Transport

DEFAULT_ADAPTER = "ELM327 v1.5"
CAN_NAME = "ISO 15765-4 (CAN 11/500)"
SSM_ID = bytes.fromhex("a1b2c3")
ROM_ID = bytes.fromhex("0011223344")
RUN_ID = "0123456789abcdef0123456789abcdef"


def capabilities(
    *,
    p70: bool = True,
    p63: bool = True,
    p64: bool = True,
    p69: bool = True,
    p1: bool = True,
    p2: bool = True,
    p3: bool = True,
    p4: bool = True,
) -> bytes:
    values = bytearray(96)
    for enabled, index, bit in (
        (p70, 47, 4),
        (p63, 47, 7),
        (p64, 47, 6),
        (p69, 47, 5),
        (p1, 0, 7),
        (p2, 0, 6),
        (p3, 0, 5),
        (p4, 0, 4),
    ):
        if enabled:
            values[index] |= 1 << bit
    return bytes(values)


def make_identity(
    *,
    ssm_id: bytes = SSM_ID,
    rom_id: bytes = ROM_ID,
    caps: bytes | None = None,
) -> EcuIdentity:
    return EcuIdentity(ssm_id, rom_id, capabilities() if caps is None else caps)


def can_protocol() -> ProbeProtocol:
    return ProbeProtocol(CAN_NAME, "6", True, "CAN")


def make_reference(
    *,
    identity: EcuIdentity | None = None,
    protocol: ProbeProtocol | None = None,
    sha256: str = "a" * 64,
) -> ReferenceReport:
    return ReferenceReport(
        identity=make_identity() if identity is None else identity,
        protocol=can_protocol() if protocol is None else protocol,
        run_id=RUN_ID,
        sha256=sha256,
    )


def make_config(
    operation: Any | None = None,
    *,
    identity: EcuIdentity | None = None,
    protocol: ProbeProtocol | None = None,
    policy: SsmReadPolicy | None = None,
    timeout: float = 1.0,
) -> HardwareQa02Config:
    profile: Profile = PROFILE_BY_OPERATION[
        operation if operation is not None else next(iter(PROFILE_BY_OPERATION))
    ]
    chosen_protocol = protocol if protocol is not None else can_protocol()
    chosen_identity = identity if identity is not None else make_identity()
    reference = ReferenceReport(
        identity=chosen_identity,
        protocol=chosen_protocol,
        run_id=RUN_ID,
        sha256="a" * 64,
    )
    selected_policy = policy
    if selected_policy is None:
        selected_policy = SsmReadPolicy(
            registry_for_ids(profile.ids),
            chosen_identity.ssm_id,
            chosen_identity.rom_id,
        )
    return HardwareQa02Config(
        operation=profile.operation,
        profile=profile,
        host="127.0.0.1",
        port=1,
        timeout=timeout,
        probe=ProbeEvidence(adapter=DEFAULT_ADAPTER, protocol=chosen_protocol),
        reference=reference,
        policy=selected_policy,
        output=Path("unused-hardware-qa-02.json"),
    )


def prompt_line(text: str) -> bytes:
    return (text + "\r>").encode("ascii")


def ok() -> bytes:
    return b"OK\r>"


def can_response(body: bytes) -> bytes:
    if len(body) <= 7:
        return prompt_line(body.hex(" ").upper())
    lines = [f"{len(body):03X}", "0: " + body[:6].hex(" ").upper()]
    remaining = body[6:]
    for index in range(0, len(remaining), 7):
        lines.append(
            f"{index // 7 + 1:X}: " + remaining[index : index + 7].hex(" ").upper()
        )
    return prompt_line("\r".join(lines))


def padded_can_response(body: bytes, *, padding: bytes = b"\x00" * 6) -> bytes:
    """Encode a synthetic CAF1 reply whose last continuation is padded to seven bytes."""
    if len(body) <= 7:
        return prompt_line(body.hex(" ").upper())
    lines = [f"{len(body):03X}", "0: " + body[:6].hex(" ").upper()]
    remaining = body[6:]
    index = 1
    while len(remaining) > 7:
        lines.append(f"{index:X}: " + remaining[:7].hex(" ").upper())
        remaining = remaining[7:]
        index += 1
    if len(remaining) < 7:
        needed = 7 - len(remaining)
        if len(padding) < needed:
            raise ValueError("padding is too short for the final continuation")
        remaining += padding[:needed]
    lines.append(f"{index:X}: " + remaining.hex(" ").upper())
    return prompt_line("\r".join(lines))


def adapter_responses() -> dict[str, bytes]:
    return {
        "ATI": prompt_line(DEFAULT_ADAPTER),
        "ATE0": ok(),
        "ATL0": ok(),
        "ATS0": ok(),
    }


def ssm_responses(identity: EcuIdentity | None = None) -> dict[str, bytes]:
    chosen = make_identity() if identity is None else identity
    responses = adapter_responses()
    responses.update(
        {
            "ATSP6": ok(),
            "ATCAF1": ok(),
            "ATH0": ok(),
            "ATSH7E0": ok(),
            "ATCRA7E8": ok(),
            "AA": can_response(
                b"\xea" + chosen.ssm_id + chosen.rom_id + chosen.capabilities
            ),
        }
    )
    return responses


def probe_report_dict(
    port: int,
    *,
    host: str = "127.0.0.1",
    adapter: str = DEFAULT_ADAPTER,
    name: str = CAN_NAME,
    code: str = "6",
    family: str = "CAN",
    automatic: bool = True,
) -> dict[str, Any]:
    return {
        "status": "ok",
        "adapter": adapter,
        "ecu_protocol": {
            "name": name,
            "code": code,
            "automatic": automatic,
            "family": family,
        },
        "steps": [
            {"command": "ATI", "response": [adapter], "elapsed_ms": 0.1},
            {"command": "ATE0", "response": ["OK"], "elapsed_ms": 0.2},
            {"command": "ATL0", "response": ["OK"], "elapsed_ms": 0.3},
            {"command": "ATS0", "response": ["OK"], "elapsed_ms": 0.4},
        ],
        "host": host,
        "port": port,
    }


def identity_report_dict(
    *,
    identity: EcuIdentity | None = None,
    protocol: dict[str, Any] | None = None,
    run_id: str = RUN_ID,
) -> dict[str, Any]:
    chosen = make_identity() if identity is None else identity
    probe = (
        {"code": "6", "automatic": True, "family": "CAN"}
        if protocol is None
        else dict(protocol)
    )
    return {
        "schema_version": "hardware-qa/1",
        "run_id": run_id,
        "operation": "ssm-id",
        "started_utc": "2026-01-01T00:00:00.000000Z",
        "ended_utc": "2026-01-01T00:00:01.000000Z",
        "elapsed_ms": 1000.0,
        "status": "ok",
        "last_phase": "complete",
        "protocol": {"probe": probe, "confirmed": None},
        "steps": [
            {
                "phase": "ATI",
                "command": "ATI",
                "status": "ok",
                "error_code": None,
                "completed_utc": "2026-01-01T00:00:00.100000Z",
                "elapsed_ms": 10.0,
            },
            {
                "phase": "ATE0",
                "command": "ATE0",
                "status": "ok",
                "error_code": None,
                "completed_utc": "2026-01-01T00:00:00.200000Z",
                "elapsed_ms": 10.0,
            },
            {
                "phase": "ATL0",
                "command": "ATL0",
                "status": "ok",
                "error_code": None,
                "completed_utc": "2026-01-01T00:00:00.300000Z",
                "elapsed_ms": 10.0,
            },
            {
                "phase": "ATS0",
                "command": "ATS0",
                "status": "ok",
                "error_code": None,
                "completed_utc": "2026-01-01T00:00:00.400000Z",
                "elapsed_ms": 10.0,
            },
            {
                "phase": "ssm_initialize",
                "command": None,
                "status": "ok",
                "error_code": None,
                "completed_utc": "2026-01-01T00:00:00.900000Z",
                "elapsed_ms": 50.0,
            },
        ],
        "obd": None,
        "ssm": {
            "transport": "can",
            "ssm_id": chosen.ssm_id.hex(),
            "rom_id": chosen.rom_id.hex(),
            "capabilities": chosen.capabilities.hex(),
            "capabilities_length": 96,
            "measured_utc": "2026-01-01T00:00:00.800000Z",
            "elapsed_ms": 40.0,
        },
        "error_code": None,
        "cleanup_error": None,
    }


def write_probe(directory: Path, port: int, **overrides: Any) -> Path:
    path = directory / "B.json"
    path.write_text(
        json.dumps(probe_report_dict(port, **overrides)),
        encoding="utf-8",
    )
    return path


def write_identity(
    directory: Path,
    *,
    report: dict[str, Any] | None = None,
    name: str = "identity.json",
) -> Path:
    path = directory / name
    path.write_text(
        json.dumps(identity_report_dict() if report is None else report),
        encoding="utf-8",
    )
    return path


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def qa02_args(
    operation: Any,
    *,
    port: int,
    probe_report: Path,
    identity_report: Path,
    identity_sha256: str,
    output: Path,
    stage: str | None = None,
    host: str = "127.0.0.1",
    timeout: str | None = None,
    confirm_read: bool = True,
    confirm_ssm: str | None = "can",
    confirm_stage: bool = True,
    confirm_idle: bool = False,
) -> list[str]:
    profile: Profile = PROFILE_BY_OPERATION[operation]
    chosen_stage = profile.stage if stage is None else stage
    arguments = [
        profile.operation.value,
        "--host",
        host,
        "--port",
        str(port),
        "--probe-report",
        str(probe_report),
        "--identity-report",
        str(identity_report),
        "--identity-sha256",
        identity_sha256,
        "--output",
        str(output),
    ]
    if timeout is not None:
        arguments += ["--timeout", timeout]
    if confirm_read:
        arguments.append("--confirm-read")
    if confirm_ssm is not None:
        arguments += ["--confirm-ssm", confirm_ssm]
    if confirm_stage:
        arguments += ["--confirm-stage", chosen_stage]
    if confirm_idle:
        arguments.append("--confirm-idle")
    return arguments


@contextmanager
def external_tempdir(prefix: str = "hq02-unit-") -> Iterator[Path]:
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA")
        base = (
            Path(local).parent / "LocalLow"
            if local
            else Path.home() / "AppData" / "LocalLow"
        )
    else:
        base = Path(tempfile.gettempdir())
    if not base.is_dir():
        raise RuntimeError("No local temporary directory is available")
    directory = Path(
        tempfile.mkdtemp(prefix=f"{prefix}{secrets.token_hex(4)}-", dir=base)
    )
    try:
        yield directory
    finally:
        shutil.rmtree(directory, ignore_errors=True)


class FakeClock:
    def __init__(self, start: float = 0.0) -> None:
        self.value = start
        self.sleeps: list[float] = []
        self.base = datetime(2026, 1, 1, tzinfo=UTC)

    def monotonic(self) -> float:
        return self.value

    def utc_now(self) -> str:
        moment = self.base + timedelta(seconds=self.value)
        return moment.isoformat(timespec="microseconds").replace("+00:00", "Z")

    def advance(self, seconds: float) -> None:
        self.value += seconds

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.value += max(0.0, seconds)
        await asyncio.sleep(0)
        if seconds < 0:
            raise ValueError("negative sleep")


class QueueTransport(Transport):
    """Answer each ASCII command from a per-command outcome queue."""

    def __init__(
        self,
        responses: dict[str, list[bytes | BaseException | None]],
        *,
        clock: FakeClock | None = None,
        read_duration: float = 0.0,
        connect_error: BaseException | None = None,
        connect_gate: asyncio.Event | None = None,
        close_errors: list[BaseException] | None = None,
        close_gate: asyncio.Event | None = None,
        write_gate: asyncio.Event | None = None,
    ) -> None:
        self.responses = {key: list(value) for key, value in responses.items()}
        self.clock = clock
        self.read_duration = read_duration
        self.connect_error = connect_error
        self.connect_gate = connect_gate
        self.close_errors = list(close_errors or [])
        self.close_gate = close_gate
        self.write_gate = write_gate
        self.commands: list[str] = []
        self.connect_calls = 0
        self.close_calls = 0
        self._connected = False
        self._generation = 0
        self._pending: bytes | None = None
        self._pending_error: BaseException | None = None
        self.command_event = asyncio.Event()
        self.close_started_event = asyncio.Event()
        self.closed_event = asyncio.Event()
        self.close_cancelled_event = asyncio.Event()
        self.handler_errors: list[BaseException] = []

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def connection_generation(self) -> int:
        return self._generation

    async def connect(self) -> None:
        self.connect_calls += 1
        if self.connect_error is not None:
            raise self.connect_error
        if self.connect_gate is not None:
            await self.connect_gate.wait()
        self._connected = True
        self._generation += 1

    async def write(self, data: bytes) -> None:
        if not self._connected:
            from subaru_mcp.exceptions import TransportDisconnected

            raise TransportDisconnected("not connected")
        if not data.endswith(b"\r"):
            raise AssertionError("command must end with CR")
        if self.write_gate is not None:
            await self.write_gate.wait()
        command = data[:-1].decode("ascii")
        self.commands.append(command)
        self.command_event.set()
        self._pending = None
        self._pending_error = None
        queue = self.responses.get(command)
        if not queue:
            self._pending = prompt_line("?")
            return
        outcome = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(outcome, BaseException):
            self._pending_error = outcome
        elif outcome is not None:
            self._pending = outcome

    async def read(self, max_bytes: int = 4096) -> bytes:
        if self._pending_error is not None:
            error = self._pending_error
            self._pending_error = None
            self._pending = None
            if self.clock is not None:
                self.clock.advance(self.read_duration)
            raise error
        if self._pending is None:
            await asyncio.Future()
        payload = self._pending
        self._pending = None
        if self.clock is not None:
            self.clock.advance(self.read_duration)
        return payload[:max_bytes]

    async def close(self) -> None:
        self.close_calls += 1
        self.close_started_event.set()
        if self.close_gate is not None:
            try:
                await self.close_gate.wait()
            except asyncio.CancelledError:
                self._connected = False
                self.closed_event.set()
                self.close_cancelled_event.set()
                raise
        self._connected = False
        self.closed_event.set()
        if self.close_errors:
            raise self.close_errors.pop(0)


def single_ssm_script(
    operation: Any,
    *,
    identity: EcuIdentity | None = None,
    reads: dict[int, int] | None = None,
    fake_clock: FakeClock | None = None,
    read_duration: float = 0.0,
    repeats: int = 1,
) -> QueueTransport:
    profile: Profile = PROFILE_BY_OPERATION[operation]
    script = ssm_responses(identity)
    value_map = reads or {}
    for identifier in profile.ids:
        from subaru_mcp.hardware_qa02.catalog import TRUSTED_BY_ID

        address = TRUSTED_BY_ID[identifier].address
        raw = value_map.get(address, 0x12)
        command = f"A800{address:06X}"
        script[command] = can_response(bytes((0xE8, raw)))
    queues: dict[str, list[bytes | BaseException | None]] = {
        key: [value] for key, value in script.items()
    }
    for identifier in profile.ids:
        from subaru_mcp.hardware_qa02.catalog import TRUSTED_BY_ID

        address = TRUSTED_BY_ID[identifier].address
        command = f"A800{address:06X}"
        queues[command] = [script[command]] * (profile.cycles * repeats)
    return QueueTransport(
        queues,
        clock=fake_clock,
        read_duration=read_duration,
    )
