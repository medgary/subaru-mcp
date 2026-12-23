import asyncio
import json
import os
import sys

import pytest

from subaru_mcp.probe import main, probe
from subaru_mcp.transport.tcp import TcpTransport


async def run_cli(port, output, *extra):
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "subaru_mcp.probe",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--output",
        str(output),
        *extra,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
    )
    try:
        await asyncio.wait_for(process.communicate(), 10)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    return process.returncode


@pytest.mark.asyncio
@pytest.mark.parametrize("fail", [False, True])
async def test_cli_loopback(tmp_path, fail):
    commands = []
    closed = asyncio.Event()

    async def handler(reader, writer):
        try:
            while data := await reader.readuntil(b"\r"):
                commands.append(data)
                response = b"ELM327 v1.5\r>" if data == b"ATI\r" else b"OK\r>"
                if fail and data == b"ATL0\r":
                    response = b"?\r>"
                writer.write(response[:2])
                await writer.drain()
                writer.write(response[2:])
                await writer.drain()
        except asyncio.IncompleteReadError:
            pass
        finally:
            writer.close()
            await writer.wait_closed()
            closed.set()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    output = tmp_path / "report.json"
    async with server:
        port = server.sockets[0].getsockname()[1]
        assert await run_cli(port, output) == int(fail)
        await asyncio.wait_for(closed.wait(), 2)
        result = json.loads(output.read_text(encoding="utf-8"))
        assert result["status"] == ("error" if fail else "ok")
        assert result["adapter"] == "ELM327 v1.5"
        assert result["ecu_protocol"] is None
        assert result["port"] == port
        assert len(result["steps"]) == (2 if fail else 4)
        assert commands == [b"ATI\r", b"ATE0\r", b"ATL0\r"] + (
            [] if fail else [b"ATS0\r"]
        )
        original = output.read_bytes()
        assert await run_cli(port, output) == 1
        assert output.read_bytes() == original
        assert len(commands) == (3 if fail else 4)
    assert list(tmp_path.iterdir()) == [output]


@pytest.mark.parametrize("timeout", ["0", "-1", "nan", "inf"])
def test_invalid_timeout(tmp_path, timeout):
    with pytest.raises(SystemExit) as exc:
        main(
            [
                "--host",
                "localhost",
                "--port",
                "1",
                "--timeout",
                timeout,
                "--output",
                str(tmp_path / "r.json"),
            ]
        )
    assert exc.value.code == 2
    assert not list(tmp_path.iterdir())


def test_publish_failure(tmp_path, monkeypatch):
    async def fake_probe(*args, **kwargs):
        return {"status": "ok"}

    def fail_link(*args):
        raise OSError("publication failed")

    monkeypatch.setattr("subaru_mcp.probe.probe", fake_probe)
    monkeypatch.setattr("subaru_mcp.probe.os.link", fail_link)
    assert (
        main(
            ["--host", "localhost", "--port", "1", "--output", str(tmp_path / "r.json")]
        )
        == 1
    )
    assert not list(tmp_path.iterdir())


@pytest.mark.asyncio
async def test_probe_cancel():
    received = asyncio.Event()
    closed = asyncio.Event()

    async def handler(reader, writer):
        try:
            assert await reader.readuntil(b"\r") == b"ATI\r"
            received.set()
            assert await reader.read() == b""
        finally:
            writer.close()
            await writer.wait_closed()
            closed.set()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    async with server:
        transport = TcpTransport("127.0.0.1", server.sockets[0].getsockname()[1])
        task = asyncio.create_task(probe(transport))
        await asyncio.wait_for(received.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.wait_for(closed.wait(), 2)
        assert not transport.connected
