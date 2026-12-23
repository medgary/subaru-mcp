import asyncio
import json

import pytest

from subaru_mcp.elm.driver import ElmCommandRejected, ElmDriver
from subaru_mcp.probe import main, probe
from subaru_mcp.transport.tcp import TcpTransport


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["default", "success", "error", "timeout"])
async def test_protocol_loopback(mode):
    commands = []
    closed = asyncio.Event()
    replies = {
        b"ATI\r": b"ELM327 v1.5\r>",
        b"0100\r": b"SEARCHING...\r4100BE3EB813\r410000000000\r>",
        b"ATDP\r": b"AUTO, ISO 15765-4 (CAN 11/500)\r>",
        b"ATDPN\r": b"A6\r>",
    }

    async def handler(reader, writer):
        try:
            while data := await reader.readuntil(b"\r"):
                commands.append(data)
                if data == b"0100\r":
                    if mode == "timeout":
                        await reader.read()
                        break
                    if mode == "error":
                        writer.write(b"NO DATA\r>")
                        await writer.drain()
                        continue
                    await asyncio.sleep(0.12)
                writer.write(replies.get(data, b"OK\r>"))
                await writer.drain()
        except asyncio.IncompleteReadError:
            pass
        finally:
            writer.close()
            await writer.wait_closed()
            closed.set()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    async with server:
        transport = TcpTransport(
            "127.0.0.1", server.sockets[0].getsockname()[1], timeout=0.1
        )
        result = await probe(
            transport,
            timeout=0.1,
            detect_protocol=mode != "default",
            protocol_timeout=0.5,
        )
        await asyncio.wait_for(closed.wait(), 2)
        assert not transport.connected
    assert commands[:4] == [b"ATI\r", b"ATE0\r", b"ATL0\r", b"ATS0\r"]
    expected = {
        "default": [],
        "success": [b"ATSP0\r", b"0100\r", b"ATDP\r", b"ATDPN\r"],
        "error": [b"ATSP0\r", b"0100\r"],
        "timeout": [b"ATSP0\r", b"0100\r"],
    }
    assert commands[4:] == expected[mode]
    assert result["status"] == ("ok" if mode in {"default", "success"} else "error")
    assert len(result["steps"]) == 4
    assert result["adapter"] == "ELM327 v1.5"
    if mode == "success":
        assert result["ecu_protocol"]["family"] == "CAN"
    else:
        assert result["ecu_protocol"] is None
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize(
    "command", ["04", "08", "010C", "ATSH7E0", "ATSP0\r04", "ATI", ""]
)
@pytest.mark.asyncio
async def test_protocol_allowlist(command):
    transport = TcpTransport("localhost", 1)
    with pytest.raises(ElmCommandRejected):
        await ElmDriver(transport).protocol_command(command)


@pytest.mark.parametrize("value", ["0", "-1", "nan", "inf"])
def test_invalid_protocol_timeout(tmp_path, value):
    with pytest.raises(SystemExit) as exc:
        main(
            [
                "--host",
                "localhost",
                "--port",
                "1",
                "--output",
                str(tmp_path / "r.json"),
                "--protocol-timeout",
                value,
            ]
        )
    assert exc.value.code == 2
    assert not list(tmp_path.iterdir())


@pytest.mark.asyncio
async def test_protocol_subprocess(tmp_path):
    import os
    import sys

    commands = []
    closed = asyncio.Event()

    async def handler(reader, writer):
        replies = {
            b"ATI\r": b"ELM327\r>",
            b"0100\r": b"4100BE3EB813\r>",
            b"ATDP\r": b"ISO 9141-2\r>",
            b"ATDPN\r": b"A3\r>",
        }
        try:
            while data := await reader.readuntil(b"\r"):
                commands.append(data)
                writer.write(replies.get(data, b"OK\r>"))
                await writer.drain()
        except asyncio.IncompleteReadError:
            pass
        finally:
            writer.close()
            await writer.wait_closed()
            closed.set()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    output = tmp_path / "ecu.json"
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    async with server:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "subaru_mcp.probe",
            "--host",
            "127.0.0.1",
            "--port",
            str(server.sockets[0].getsockname()[1]),
            "--output",
            str(output),
            "--detect-protocol",
            "--protocol-timeout",
            "2",
            env=env,
        )
        try:
            assert await asyncio.wait_for(process.wait(), 10) == 0
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
        await asyncio.wait_for(closed.wait(), 2)
    result = json.loads(output.read_text(encoding="utf-8"))
    assert result["ecu_protocol"]["family"] == "K-Line"
    assert commands == [
        b"ATI\r",
        b"ATE0\r",
        b"ATL0\r",
        b"ATS0\r",
        b"ATSP0\r",
        b"0100\r",
        b"ATDP\r",
        b"ATDPN\r",
    ]
