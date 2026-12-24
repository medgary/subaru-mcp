"""Exercise CLI lifecycle with real loopback sockets."""

import asyncio
import socket
import sys
from contextlib import asynccontextmanager, suppress

import pytest

from subaru_mcp.simulator.cli import _run, main, parse_args


@asynccontextmanager
async def running_cli(capsys, *options):
    task = asyncio.create_task(_run(parse_args(["--port", "0", *options])))
    try:
        async with asyncio.timeout(5):
            while True:
                if task.done():
                    task.result()
                    raise AssertionError("CLI stopped before startup")
                output = capsys.readouterr().out
                if "Listening on 127.0.0.1:" in output:
                    port = int(output.strip().rsplit(":", 1)[1])
                    break
                await asyncio.sleep(0.01)
        yield port
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await asyncio.wait_for(task, 5)


async def exchange(reader, writer, command):
    writer.write(command.encode("ascii") + b"\r")
    await writer.drain()
    return await asyncio.wait_for(reader.readuntil(b">"), 5)


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", ["3", "6"])
async def test_cli_protocol(capsys, protocol):
    async with running_cli(capsys, "--protocol", protocol, "--time-scale", "0") as port:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        try:
            assert b"ELM327" in await exchange(reader, writer, "ATI")
            assert b"A" + protocol.encode() in await exchange(reader, writer, "ATDPN")
            assert b"?" in await exchange(reader, writer, "04")
            assert b"41 0C 0C 80" in await exchange(reader, writer, "010C")
        finally:
            writer.close()
            await writer.wait_closed()
    with pytest.raises(OSError):
        await asyncio.open_connection("127.0.0.1", port)


@pytest.mark.asyncio
@pytest.mark.parametrize("scale", ["0", "1000"])
async def test_cli_clock(capsys, scale):
    async with running_cli(capsys, "--time-scale", scale) as port:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        try:
            if scale == "0":
                await asyncio.sleep(0.25)
                assert b"41 05 69" in await exchange(reader, writer, "0105")
            else:
                async with asyncio.timeout(5):
                    while b"41 05 83" not in await exchange(reader, writer, "0105"):
                        await asyncio.sleep(0.05)
        finally:
            writer.close()
            await writer.wait_closed()


@pytest.mark.asyncio
async def test_cli_fault_profile(capsys):
    async with running_cli(capsys, "--fault-profile", "unstable_connection") as port:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        try:
            for _ in range(4):
                assert b"ELM327" in await exchange(reader, writer, "ATI")
            writer.write(b"ATI\r")
            await writer.drain()
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(reader.readuntil(b">"), 0.2)
        finally:
            writer.close()
            await writer.wait_closed()


def test_bind_failure(capsys):
    with socket.socket() as listener:
        if sys.platform == "win32":
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        assert main(["--port", str(listener.getsockname()[1])]) == 1
    assert "Simulator error:" in capsys.readouterr().err


def test_keyboard_interrupt(monkeypatch):
    async def interrupted(_args):
        raise KeyboardInterrupt

    monkeypatch.setattr("subaru_mcp.simulator.cli._run", interrupted)
    assert main([]) == 0
