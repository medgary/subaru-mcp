import json
from pathlib import Path

import pytest

from subaru_mcp.exceptions import TransportError
from subaru_mcp.probe import main, probe


class FakeTransport:
    def __init__(self, *, fail_connect=False, fail_command=False):
        self.connected = False
        self.fail_connect = fail_connect
        self.fail_command = fail_command
        self.commands = []
        self.closed = False

    async def connect(self):
        if self.fail_connect:
            raise TransportError("offline")
        self.connected = True

    async def close(self):
        self.connected = False
        self.closed = True

    async def write(self, data):
        self.commands.append(data)

    async def read(self, max_bytes=4096):
        if self.fail_command:
            return b"?\r>"
        return b"ELM327 v1.5\r>" if self.commands[-1] == b"ATI\r" else b"OK\r>"


@pytest.mark.asyncio
async def test_success():
    transport = FakeTransport()
    result = await probe(transport)
    assert result["status"] == "ok"
    assert result["adapter"] == "ELM327 v1.5"
    assert result["ecu_protocol"] is None
    assert transport.commands == [b"ATI\r", b"ATE0\r", b"ATL0\r", b"ATS0\r"]
    assert [step["command"] for step in result["steps"]] == [
        "ATI",
        "ATE0",
        "ATL0",
        "ATS0",
    ]
    assert all(step["elapsed_ms"] >= 0 for step in result["steps"])
    assert transport.closed and not transport.connected
    json.dumps(result, allow_nan=False)


@pytest.mark.asyncio
@pytest.mark.parametrize("connect_failure", [True, False])
async def test_failure(connect_failure):
    transport = FakeTransport(
        fail_connect=connect_failure, fail_command=not connect_failure
    )
    result = await probe(transport)
    assert result["status"] == "error"
    assert result["error"]
    assert transport.closed and not transport.connected
    assert transport.commands == ([] if connect_failure else [b"ATI\r"])


@pytest.mark.parametrize("port", ["0", "65536"])
def test_invalid_port(port, tmp_path: Path):
    with pytest.raises(SystemExit) as exc:
        main(
            [
                "--host",
                "localhost",
                "--port",
                port,
                "--output",
                str(tmp_path / "r.json"),
            ]
        )
    assert exc.value.code == 2
