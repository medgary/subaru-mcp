"""Shared fakes and synthetic fixtures for Hardware QA CLI unit tests."""

import asyncio
import os
import secrets
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from subaru_mcp.hardware.config import (
    HardwareConfig,
    Operation,
    ProbeEvidence,
    ProbeProtocol,
)
from subaru_mcp.transport.base import Transport

DEFAULT_ADAPTER = "ELM327 v1.5"
CAN_NAME = "ISO 15765-4 (CAN 11/500)"
KLINE_NAME = "ISO 9141-2"


@contextmanager
def external_tempdir(prefix: str = "hq01-unit-") -> Iterator[Path]:
    """Create a temporary directory outside the repository.

    On the Windows review host the project interpreter runs at low integrity;
    LocalLow is the standard local writable location for such processes.
    """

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


def can_protocol() -> ProbeProtocol:
    return ProbeProtocol(CAN_NAME, "6", True, "CAN")


def kline_protocol() -> ProbeProtocol:
    return ProbeProtocol(KLINE_NAME, "3", True, "K-Line")


def make_config(
    *,
    operation: Operation = Operation.INVENTORY,
    protocol: ProbeProtocol | None = None,
    adapter: str = DEFAULT_ADAPTER,
    timeout: float = 1.0,
    confirm_ssm: str | None = None,
    host: str = "127.0.0.1",
    port: int = 1,
) -> HardwareConfig:
    chosen = protocol if protocol is not None else can_protocol()
    return HardwareConfig(
        operation=operation,
        host=host,
        port=port,
        timeout=timeout,
        probe=ProbeEvidence(adapter=adapter, protocol=chosen),
        output=Path("unused-hardware-qa.json"),
        confirm_ssm=confirm_ssm,
    )


def prompt_line(text: str) -> bytes:
    return (text + "\r>").encode("ascii")


def ok() -> bytes:
    return b"OK\r>"


def adapter_responses(
    adapter: str = DEFAULT_ADAPTER,
    *,
    protocol: str = "6",
    name: str | None = None,
) -> dict[str, bytes]:
    if name is None:
        name = CAN_NAME if protocol == "6" else KLINE_NAME
    return {
        "ATI": prompt_line(adapter),
        "ATE0": ok(),
        "ATL0": ok(),
        "ATS0": ok(),
        "ATSP0": ok(),
        "ATDP": prompt_line(name),
        "ATDPN": prompt_line("A" + protocol),
    }


def can_response(body: bytes) -> bytes:
    """Encode an ELM CAN response exactly as isolated multiline HEX lines."""

    if len(body) <= 7:
        return prompt_line(body.hex(" ").upper())
    lines = [f"{len(body):03X}", "0: " + body[:6].hex(" ").upper()]
    remaining = body[6:]
    for index in range(0, len(remaining), 7):
        lines.append(
            f"{index // 7 + 1:X}: " + remaining[index : index + 7].hex(" ").upper()
        )
    return prompt_line("\r".join(lines))


def kline_response(body: bytes) -> bytes:
    frame = bytes((0x80, 0xF0, 0x10, len(body))) + body
    frame += bytes((sum(frame) & 0xFF,))
    return prompt_line(frame.hex(" ").upper())


class ScriptedTransport(Transport):
    """In-memory transport answering each command once from a fixed script."""

    def __init__(
        self,
        responses: dict[str, bytes | BaseException | None],
        *,
        connect_error: BaseException | None = None,
        close_error: BaseException | None = None,
        close_errors: list[BaseException] | None = None,
        close_gate: asyncio.Event | None = None,
    ) -> None:
        self.responses = dict(responses)
        self.connect_error = connect_error
        self.close_error = close_error
        self.close_errors = list(close_errors or [])
        self.close_gate = close_gate
        self.commands: list[str] = []
        self.connect_calls = 0
        self.close_calls = 0
        self.close_outcomes: list[str] = []
        self._connected = False
        self._pending: bytes | None = None
        self._pending_error: BaseException | None = None
        self.command_event = asyncio.Event()
        self.closed_event = asyncio.Event()
        self.close_started_event = asyncio.Event()
        self.close_cancelled_event = asyncio.Event()
        self._generation = 0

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
        self._connected = True
        self._generation += 1

    async def write(self, data: bytes) -> None:
        if not self._connected:
            from subaru_mcp.exceptions import TransportDisconnected

            raise TransportDisconnected("not connected")
        if not data.endswith(b"\r"):
            raise AssertionError("command must end with CR")
        command = data[:-1].decode("ascii")
        self.commands.append(command)
        self.command_event.set()
        self._pending = None
        self._pending_error = None
        outcome = self.responses.get(command, b"?\r>")
        if isinstance(outcome, BaseException):
            self._pending_error = outcome
        elif outcome is not None:
            self._pending = outcome

    async def read(self, max_bytes: int = 4096) -> bytes:
        if self._pending_error is not None:
            error = self._pending_error
            self._pending_error = None
            raise error
        if self._pending is None:
            await asyncio.Future()
        payload = self._pending
        self._pending = None
        assert payload is not None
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
                self.close_outcomes.append("cancelled")
                raise
        self._connected = False
        self.closed_event.set()
        if self.close_errors:
            error = self.close_errors.pop(0)
        else:
            error = self.close_error
        if error is not None:
            self.close_outcomes.append(type(error).__name__)
            raise error
        self.close_outcomes.append("ok")


def command_getter(transport: ScriptedTransport) -> list[str]:
    return transport.commands


def assert_no_private_data(value: Any, marker: str) -> None:
    assert marker not in repr(value)
