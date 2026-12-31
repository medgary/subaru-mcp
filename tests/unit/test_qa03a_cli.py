import asyncio
from collections.abc import Mapping
from pathlib import Path

import pytest

from subaru_mcp.hardware_qa03a.cli import main
from subaru_mcp.hardware_qa03a.config import (
    ConfigurationError,
    HelpRequested,
    SegmentedConfig,
    parse_arguments,
    render_help,
)
from subaru_mcp.hardware_qa03a.runner import new_report, run, status_ok

_BASE: dict[str, str] = {
    "ATE0": "OK",
    "ATSP6": "OK",
    "ATCAF1": "OK",
    "ATCAF0": "OK",
    "ATH0": "OK",
    "ATSH7E0": "OK",
    "ATCRA7E8": "OK",
    "AA": "EA A2 10 11 51 42 58 40 07 F3",
    "1008A80000000700": "30 00 00 00 00 00 00 00",
    "2100080000000000": "03 E8 00 2F 00 00 00 00",
}


class AdapterTransport:
    def __init__(self, answers: Mapping[str, str]) -> None:
        self.answers = {command.upper(): answer for command, answer in answers.items()}
        self.writes: list[str] = []
        self._pending = b""
        self.connection_generation = 0

    async def connect(self) -> None:
        self.connection_generation += 1

    async def close(self) -> None:
        return None

    async def write(self, data: bytes) -> None:
        command = data.decode("ascii").strip()
        self.writes.append(command)
        self._pending += (
            f"{command}\r{self.answers.get(command.upper(), '?')}\r\r>".encode()
        )
        await asyncio.sleep(0)

    async def read(self, max_bytes: int = 4096) -> bytes:
        await asyncio.sleep(0)
        if not self._pending:
            await asyncio.sleep(60)
        chunk, self._pending = self._pending[:max_bytes], self._pending[max_bytes:]
        return chunk


def _config(**overrides: object) -> SegmentedConfig:
    values: dict[str, object] = {
        "host": "127.0.0.1",
        "port": 35000,
        "timeout": 5.0,
        "addresses": (0x000007, 0x000008),
        "output": None,
    }
    values.update(overrides)
    return SegmentedConfig(**values)  # type: ignore[arg-type]


def test_valid_configuration() -> None:
    config = parse_arguments(
        [
            "--host",
            "192.168.0.10",
            "--address",
            "0x000007",
            "--address",
            "000008",
            "--accept-manual-framing",
        ]
    )
    assert config.host == "192.168.0.10"
    assert config.port == 35000
    assert config.timeout == 5.0
    assert config.addresses == (0x000007, 0x000008)
    assert config.output is None


def test_four_addresses_are_allowed() -> None:
    config = parse_arguments(
        [
            "--host",
            "127.0.0.1",
            "--address",
            "0x000007",
            "--address",
            "0x000008",
            "--address",
            "0x000009",
            "--address",
            "0x00000A",
            "--accept-manual-framing",
        ]
    )
    assert len(config.addresses) == 4


def test_acknowledgement_is_required() -> None:
    with pytest.raises(ConfigurationError) as error:
        parse_arguments(
            ["--host", "127.0.0.1", "--address", "0x000007", "--address", "0x000008"]
        )
    assert "accept-manual-framing" in str(error.value)


@pytest.mark.parametrize(
    "addresses",
    [
        ["0x000007"],
        ["0x000007", "0x000008", "0x000009", "0x00000A", "0x00000B"],
        ["0x000007", "0x000007"],
        ["0x000007", "0xXYZ008"],
        ["0x000007", "0000008"],
    ],
)
def test_invalid_addresses(addresses: list[str]) -> None:
    arguments = ["--host", "127.0.0.1", "--accept-manual-framing"]
    for address in addresses:
        arguments.extend(["--address", address])
    with pytest.raises(ConfigurationError):
        parse_arguments(arguments)


def test_host_must_be_a_local_network_address() -> None:
    for host in ("8.8.8.8", "adapter.local"):
        with pytest.raises(ConfigurationError):
            parse_arguments(
                [
                    "--host",
                    host,
                    "--address",
                    "0x000007",
                    "--address",
                    "0x000008",
                    "--accept-manual-framing",
                ]
            )


def test_unknown_option_is_refused() -> None:
    with pytest.raises(ConfigurationError):
        parse_arguments(
            [
                "--host",
                "127.0.0.1",
                "--address",
                "0x000007",
                "--address",
                "0x000008",
                "--accept-manual-framing",
                "--force",
            ]
        )


def test_relative_output_is_refused() -> None:
    with pytest.raises(ConfigurationError):
        parse_arguments(
            [
                "--host",
                "127.0.0.1",
                "--address",
                "0x000007",
                "--address",
                "0x000008",
                "--accept-manual-framing",
                "--output",
                "report.json",
            ]
        )


def test_output_inside_the_repository_is_refused() -> None:
    with pytest.raises(ConfigurationError):
        parse_arguments(
            [
                "--host",
                "127.0.0.1",
                "--address",
                "0x000007",
                "--address",
                "0x000008",
                "--accept-manual-framing",
                "--output",
                str(Path.cwd() / "qa03a-report.json"),
            ]
        )


def test_help_is_a_request_not_an_error() -> None:
    with pytest.raises(HelpRequested):
        parse_arguments(["--help"])
    assert "--accept-manual-framing" in render_help()
    assert "sha-256" in render_help().lower()


def test_main_reports_invalid_configuration(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--host", "127.0.0.1"]) == 2
    assert "Invalid configuration" in capsys.readouterr().err


def test_main_prints_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--help"]) == 0
    assert "QA-03A" in capsys.readouterr().out


@pytest.mark.asyncio
async def test_runner_reports_the_group_answer() -> None:
    transport = AdapterTransport(_BASE)
    report = await run(_config(), transport)  # type: ignore[arg-type]
    assert status_ok(report)
    assert report["values"] == ["0x00", "0x2F"]
    assert report["frames_sent"] == 2
    assert report["identity"] == {
        "length": 10,
        "sha256_16": report["identity"]["sha256_16"],
        "reported_ssm_id_length": 3,
    }
    assert len(report["identity"]["sha256_16"]) == 16
    assert report["flow_control"] == {
        "status": "continue",
        "block_size": 0,
        "separation_time": 0,
    }
    assert transport.writes[-1] == "ATCAF1"


@pytest.mark.asyncio
async def test_runner_reports_a_refused_framing() -> None:
    answers = dict(_BASE)
    answers.pop("ATCAF0")
    report = await run(_config(), AdapterTransport(answers))  # type: ignore[arg-type]
    assert report["status"] == "error"
    assert report["error_code"] == "framing_failed"
    assert report["values"] is None


@pytest.mark.asyncio
async def test_runner_reports_missing_identity() -> None:
    answers = dict(_BASE)
    answers.pop("AA")
    report = await run(_config(), AdapterTransport(answers))  # type: ignore[arg-type]
    assert report["status"] == "error"
    assert report["error_code"] == "identity_failed"
    assert report["identity"] is None


def test_report_names_no_identifiers() -> None:
    report = new_report(_config())
    assert "rom_id" not in report and "vin" not in report
    assert report["addresses"] == ["0x000007", "0x000008"]
