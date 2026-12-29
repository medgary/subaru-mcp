"""Loopback server and subprocess helpers for Hardware QA CLI tests."""

import asyncio
import json
import os
import secrets
import shutil
import sys
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Self

REPO_ROOT = Path(__file__).resolve().parents[2]
STALL = object()
CLOSE = object()

DEFAULT_ADAPTER = "ELM327 v1.5"
CAN_NAME = "ISO 15765-4 (CAN 11/500)"
KLINE_NAME = "ISO 9141-2"


@dataclass(frozen=True)
class CliResult:
    returncode: int
    stdout: str
    stderr: str


@contextmanager
def external_tempdir(prefix: str = "hq01-integration-") -> Iterator[Path]:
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


def prompt_line(text: str) -> bytes:
    return (text + "\r>").encode("ascii")


def ok() -> bytes:
    return b"OK\r>"


def adapter_script(
    *, adapter: str = DEFAULT_ADAPTER, protocol: str = "6", name: str | None = None
) -> dict[str, bytes | object]:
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


def obd_script(
    first: str | None,
    second: str | None = "00002000",
    *,
    scalars: dict[str, str] | None = None,
    adapter: str = DEFAULT_ADAPTER,
    protocol: str = "6",
    name: str | None = None,
) -> dict[str, bytes | object]:
    script = adapter_script(adapter=adapter, protocol=protocol, name=name)
    if first is None:
        script["0100"] = prompt_line("NO DATA")
    else:
        script["0100"] = prompt_line(f"4100 {first}")
        if int(first, 16) & 1:
            script["0120"] = (
                prompt_line("NO DATA")
                if second is None
                else prompt_line(f"4120 {second}")
            )
    for pid, payload in (scalars or {}).items():
        script[f"01{pid}"] = prompt_line(f"41{pid}{payload}")
    return script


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


def kline_frame(body: bytes) -> bytes:
    frame = bytes((0x80, 0xF0, 0x10, len(body))) + body
    return frame + bytes((sum(frame) & 0xFF,))


def kline_response(body: bytes) -> bytes:
    return prompt_line(kline_frame(body).hex(" ").upper())


def can_ssm_script(
    *,
    ssm_id: bytes = bytes((0x01, 0x23, 0x45)),
    rom_id: bytes = bytes((0x10, 0x20, 0x30, 0x40, 0x50)),
    capabilities: bytes = b"\xaa\xbb",
    adapter: str = DEFAULT_ADAPTER,
) -> dict[str, bytes | object]:
    script = adapter_script(adapter=adapter)
    script.update(
        {
            "ATSP6": ok(),
            "ATCAF1": ok(),
            "ATH0": ok(),
            "ATSH7E0": ok(),
            "ATCRA7E8": ok(),
            "AA": can_response(b"\xea" + ssm_id + rom_id + capabilities),
        }
    )
    return script


def kline_ssm_script(
    *,
    ssm_id: bytes = bytes((0x01, 0x23, 0x45)),
    rom_id: bytes = bytes((0x10, 0x20, 0x30, 0x40, 0x50)),
    capabilities: bytes = b"\xaa\xbb",
    adapter: str = DEFAULT_ADAPTER,
) -> dict[str, bytes | object]:
    script = adapter_script(adapter=adapter, protocol="3")
    script.update(
        {
            "ATSP3": ok(),
            "ATIB48": ok(),
            "ATH1": ok(),
            "ATBI": ok(),
            "ATSH8010F0": ok(),
            "01BF": kline_response(b"\xff" + ssm_id + rom_id + capabilities),
        }
    )
    return script


class ScriptedElmServer:
    """Single-owner-style loopback server recording exact ASCII commands."""

    def __init__(
        self,
        script: dict[str, bytes | object],
        *,
        on_command: Callable[[str], None] | None = None,
    ) -> None:
        self.script = dict(script)
        self.on_command = on_command
        self.commands: list[str] = []
        self.connections = 0
        self.handler_errors: list[BaseException] = []
        self._server: asyncio.Server | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._writers: set[asyncio.StreamWriter] = set()
        self._port: int | None = None

    @property
    def port(self) -> int:
        if self._port is None:
            raise RuntimeError("Server not started")
        return self._port

    async def start(self) -> None:
        self._server = await asyncio.start_server(
            self._accept, "127.0.0.1", 0, limit=4096
        )
        self._port = int(self._server.sockets[0].getsockname()[1])

    def _accept(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        task = asyncio.create_task(self._handle(reader, writer))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def reset_log(self) -> None:
        self.commands.clear()
        self.connections = 0

    async def wait_connections(self, minimum: int, *, timeout: float = 3.0) -> None:
        async with asyncio.timeout(timeout):
            while self.connections < minimum:
                await asyncio.sleep(0.005)

    async def wait_command(
        self, command: str, *, minimum: int = 1, timeout: float = 3.0
    ) -> None:
        async with asyncio.timeout(timeout):
            while self.commands.count(command) < minimum:
                await asyncio.sleep(0.005)

    async def _handle(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        self.connections += 1
        self._writers.add(writer)
        try:
            while True:
                raw = await reader.readuntil(b"\r")
                command = raw[:-1].decode("ascii")
                self.commands.append(command)
                if self.on_command is not None:
                    self.on_command(command)
                outcome = self.script.get(command, b"?\r>")
                if outcome is STALL:
                    await reader.read(1)
                    break
                if outcome is CLOSE:
                    break
                assert isinstance(outcome, bytes)
                writer.write(outcome)
                await writer.drain()
        except (
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
            OSError,
            UnicodeError,
        ):
            pass
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001 - record test-hook failures
            self.handler_errors.append(error)
        finally:
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()
            self._writers.discard(writer)

    async def close(self) -> None:
        server = self._server
        self._server = None
        self._port = None
        if server is not None:
            server.close()
        for writer in tuple(self._writers):
            writer.close()
        tasks = tuple(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if server is not None:
            await server.wait_closed()
        self._writers.clear()

    async def __aenter__(self) -> Self:
        await self.start()
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.close()


async def run_module(
    module: str,
    args: list[str],
    *,
    timeout: float = 15.0,
    cwd: Path = REPO_ROOT,
) -> CliResult:
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        module,
        *args,
        cwd=str(cwd),
        env=environment,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout)
    except BaseException:
        if process.returncode is None:
            process.kill()
        await process.wait()
        raise
    return CliResult(
        returncode=process.returncode if process.returncode is not None else -1,
        stdout=stdout.decode("utf-8", errors="replace").replace("\r\n", "\n"),
        stderr=stderr.decode("utf-8", errors="replace").replace("\r\n", "\n"),
    )


async def run_python_code(
    code: str,
    args: list[str],
    *,
    timeout: float = 15.0,
    cwd: Path = REPO_ROOT,
    environment_extra: dict[str, str] | None = None,
) -> CliResult:
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    if environment_extra:
        environment.update(environment_extra)
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        code,
        *args,
        cwd=str(cwd),
        env=environment,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout)
    except BaseException:
        if process.returncode is None:
            process.kill()
        await process.wait()
        raise
    return CliResult(
        returncode=process.returncode if process.returncode is not None else -1,
        stdout=stdout.decode("utf-8", errors="replace").replace("\r\n", "\n"),
        stderr=stderr.decode("utf-8", errors="replace").replace("\r\n", "\n"),
    )


def probe_report(
    port: int,
    *,
    host: str = "127.0.0.1",
    adapter: str = DEFAULT_ADAPTER,
    name: str | None = None,
    code: str = "6",
    family: str = "CAN",
    automatic: bool = True,
) -> dict[str, Any]:
    if name is None:
        name = CAN_NAME if code == "6" else KLINE_NAME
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


def write_probe_report(
    directory: Path,
    port: int,
    *,
    filename: str = "probe.json",
    **overrides: Any,
) -> Path:
    path = directory / filename
    path.write_text(
        json.dumps(probe_report(port, **overrides)),
        encoding="utf-8",
    )
    return path


def hardware_args(
    operation: str,
    *,
    port: int,
    report: Path,
    output: Path,
    host: str = "127.0.0.1",
    timeout: str | None = None,
    confirm_read: bool = True,
    confirm_ssm: str | None = None,
) -> list[str]:
    arguments = [
        operation,
        "--host",
        host,
        "--port",
        str(port),
        "--probe-report",
        str(report),
        "--output",
        str(output),
    ]
    if timeout is not None:
        arguments += ["--timeout", timeout]
    if confirm_read:
        arguments.append("--confirm-read")
    if confirm_ssm is not None:
        arguments += ["--confirm-ssm", confirm_ssm]
    return arguments


async def run_hardware(args: list[str], *, timeout: float = 15.0) -> CliResult:
    return await run_module("subaru_mcp.hardware", args, timeout=timeout)


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def no_staging_directories(directory: Path, expected: set[Path]) -> None:
    assert {item for item in directory.iterdir()} == expected


async def closed_port() -> int:
    server = await asyncio.start_server(lambda reader, writer: None, "127.0.0.1", 0)
    port = int(server.sockets[0].getsockname()[1])
    server.close()
    await server.wait_closed()
    return port
