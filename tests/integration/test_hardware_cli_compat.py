"""CLI-12: the legacy probe keeps its public behavior with and without detection."""

import asyncio

import pytest
from hardware_cli_helpers import (
    DEFAULT_ADAPTER,
    ScriptedElmServer,
    external_tempdir,
    obd_script,
    read_json,
    run_module,
)

pytestmark = pytest.mark.asyncio


async def test_legacy_probe_cli_with_and_without_protocol_detection() -> None:
    async with ScriptedElmServer(obd_script("08100000")) as server:
        with external_tempdir() as directory:
            controls = directory / "controls"
            controls.mkdir()
            adapter_only = controls / "adapter-only.json"
            adapter_result = await run_module(
                "subaru_mcp.probe",
                [
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(server.port),
                    "--timeout",
                    "1",
                    "--output",
                    str(adapter_only),
                ],
                timeout=10.0,
            )
            assert adapter_result.returncode == 0, adapter_result.stderr
            assert server.commands == ["ATI", "ATE0", "ATL0", "ATS0"]
            report = read_json(adapter_only)
            assert report["status"] == "ok"
            assert report["adapter"] == DEFAULT_ADAPTER
            assert report["ecu_protocol"] is None
            assert len(report["steps"]) == 4
            assert report["host"] == "127.0.0.1"
            assert report["port"] == server.port

            await asyncio.sleep(0.05)
            server.reset_log()
            detected = controls / "detected.json"
            detected_result = await run_module(
                "subaru_mcp.probe",
                [
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(server.port),
                    "--timeout",
                    "1",
                    "--detect-protocol",
                    "--protocol-timeout",
                    "2",
                    "--output",
                    str(detected),
                ],
                timeout=10.0,
            )
            assert detected_result.returncode == 0, detected_result.stderr
            assert server.commands == [
                "ATI",
                "ATE0",
                "ATL0",
                "ATS0",
                "ATSP0",
                "0100",
                "ATDP",
                "ATDPN",
            ]
            report = read_json(detected)
            assert report["status"] == "ok"
            assert report["adapter"] == DEFAULT_ADAPTER
            assert report["ecu_protocol"] == {
                "name": "ISO 15765-4 (CAN 11/500)",
                "code": "6",
                "automatic": True,
                "family": "CAN",
            }
            assert len(report["steps"]) == 4
            assert server.handler_errors == []
