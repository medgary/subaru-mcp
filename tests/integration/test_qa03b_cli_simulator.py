"""The QA-03B command line against the loopback simulator."""

import pytest

from subaru_mcp.hardware_qa03b.cli import main
from subaru_mcp.simulator.ecu import VirtualEcu
from subaru_mcp.simulator.elm import VirtualElm
from subaru_mcp.simulator.server import SimulatorServer


@pytest.mark.asyncio
async def test_the_summary_names_no_raw_identity(
    capsys: pytest.CaptureFixture[str],
) -> None:
    ecu = VirtualEcu(
        ssm_id=b"123",
        rom_id=b"ABCDE",
        capabilities=b"\xf0",
        memory={0x07: 0x00, 0x08: 0x30},
    )
    server = SimulatorServer(VirtualElm(ecu))
    await server.start()
    try:
        code = await _call(
            main,
            [
                "--host",
                "127.0.0.1",
                "--port",
                str(server.port),
                "--repeat",
                "2",
                "--accept-group-read",
                "--address",
                "0x000007",
                "--address",
                "0x000008",
            ],
        )
    finally:
        await server.close()
    out = capsys.readouterr().out
    assert code == 0, out
    assert "QA-03B" in out
    assert "период между чтениями: 300 мс" in out
    assert "успешных чтений: 2 из 2" in out
    assert "sha256[:16]=" in out
    assert "ABCDE" not in out
    assert "0x000007, 0x000008" in out


async def _call(function, argv):
    import asyncio

    return await asyncio.get_running_loop().run_in_executor(None, function, argv)


@pytest.mark.asyncio
async def test_a_failed_read_prints_the_frame_marks(
    capsys: pytest.CaptureFixture[str],
) -> None:
    ecu = VirtualEcu(
        ssm_id=b"123",
        rom_id=b"ABCDE",
        capabilities=b"\xf0",
        memory={0x07: 0x00, 0x08: 0x30, 0x09: 0x80, 0x0A: 0x7E},
    )
    server = SimulatorServer(VirtualElm(ecu, group_fault="no_data_last"))
    await server.start()
    try:
        code = await _call(
            main,
            [
                "--host",
                "127.0.0.1",
                "--port",
                str(server.port),
                "--repeat",
                "1",
                "--accept-group-read",
                "--address",
                "0x000007",
                "--address",
                "0x000008",
                "--address",
                "0x000009",
                "--address",
                "0x00000A",
            ],
        )
    finally:
        await server.close()
    out = capsys.readouterr().out
    assert code == 1, out
    assert "тайминги:" in out
    assert "window:ATST FF" in out
