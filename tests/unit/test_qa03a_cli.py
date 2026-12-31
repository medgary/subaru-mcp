import asyncio
from collections.abc import Mapping
from pathlib import Path

import pytest

from subaru_mcp.hardware_qa03a.cli import _print_summary, main
from subaru_mcp.hardware_qa03a.config import (
    ConfigurationError,
    HelpRequested,
    SegmentedConfig,
    parse_arguments,
    render_help,
)
from subaru_mcp.hardware_qa03a.identity import summarize_identity
from subaru_mcp.hardware_qa03a.runner import new_report, run, status_ok

_BASE: dict[str, str] = {
    "ATE0": "OK",
    "ATL0": "OK",
    "ATS0": "OK",
    "ATSP6": "OK",
    "ATCAF1": "OK",
    "ATCAF0": "OK",
    "ATH0": "OK",
    "ATSH7E0": "OK",
    "ATST 0A": "OK",
    "ATST FF": "OK",
    "ATST 32": "OK",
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
    assert report["identity"]["declared_length"] == 10
    assert report["identity"]["received_bytes"] == 10
    assert report["identity"]["complete"] is True
    assert report["identity"]["padded"] is False
    assert report["outcomes"] == ["flow_control", "answered"]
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
async def test_missing_identity_does_not_block_the_group_read() -> None:
    answers = dict(_BASE)
    answers.pop("AA")
    report = await run(_config(), AdapterTransport(answers))  # type: ignore[arg-type]
    assert status_ok(report)
    assert report["identity"] is None
    assert report["values"] == ["0x00", "0x2F"]


_TRUNCATED_IDENTITY = "\n".join(
    ["069"]
    + [
        f"{index:X}: " + " ".join(["00"] * (6 if index == 0 else 7))
        for index in range(14)
    ]
    + ["E: 00 00 00 00 00", "BUFFER FULL"]
)


@pytest.mark.asyncio
async def test_truncated_identity_is_reported_not_fatal() -> None:
    answers = dict(_BASE)
    answers["AA"] = _TRUNCATED_IDENTITY
    report = await run(_config(), AdapterTransport(answers))  # type: ignore[arg-type]
    assert status_ok(report)
    assert report["identity"]["declared_length"] == 105
    assert report["identity"]["received_bytes"] == 102
    assert report["identity"]["complete"] is False
    assert report["identity"]["buffer_full"] is True
    assert report["identity"]["padded"] is False


def test_padded_identity_counts_as_complete() -> None:
    # The adapter on the reference car pads the last line with zeroes:
    # 6 + 15*7 = 111 hex bytes against a declared length of 105.
    lines = ["069"] + [
        f"{index:X}: " + " ".join(["AB"] * (6 if index == 0 else 7))
        for index in range(16)
    ]
    summary = summarize_identity(lines)
    assert summary.declared_length == 105
    assert summary.received_bytes == 105
    assert summary.padded is True
    assert summary.complete is False, "non-zero padding is not trustworthy"


def test_zero_padding_of_the_last_line_is_accepted() -> None:
    lines = ["069"]
    lines.append("0: " + " ".join(["AB"] * 6))
    for index in range(1, 15):
        lines.append(f"{index:X}: " + " ".join(["AB"] * 7))
    lines.append("F: AB " + " ".join(["00"] * 6))
    summary = summarize_identity(lines)
    assert summary.received_bytes == 105
    assert summary.padded is True
    assert summary.complete is True


def test_report_names_no_identifiers() -> None:
    report = new_report(_config())
    assert "rom_id" not in report and "vin" not in report
    assert report["addresses"] == ["0x000007", "0x000008"]


def _identity_lines(
    declared: int, per_line: list[int], tail: str | None = None
) -> list[str]:
    lines = [f"{declared:03X}"]
    for index, size in enumerate(per_line):
        lines.append(f"{index:X}: " + " ".join(["AB"] * size))
    if tail is not None:
        lines.append(tail)
    return lines


def test_complete_identity_of_105_bytes() -> None:
    lines = _identity_lines(105, [6] + [7] * 14 + [1])
    summary = summarize_identity(lines)
    assert summary.declared_length == 105
    assert summary.received_bytes == 105
    assert summary.complete is True
    assert summary.buffer_full is False


def test_identity_without_spaces_is_counted() -> None:
    lines = ["069", "0:" + "AB" * 6, "1:" + "CD" * 7, "2:" + "00" * 5, "BUFFER FULL"]
    summary = summarize_identity(lines)
    assert summary.declared_length == 105
    assert summary.received_bytes == 18
    assert summary.complete is False
    assert summary.buffer_full is True


def test_identity_digest_is_stable_and_short() -> None:
    lines = _identity_lines(2, [2])
    first = summarize_identity(lines)
    second = summarize_identity(list(lines))
    assert first.digest == second.digest
    assert len(first.digest) == 16


@pytest.mark.asyncio
async def test_report_carries_outcomes_and_windows() -> None:
    answers = dict(_BASE)
    answers["100EA80000000700"] = "30 00 00 00 00 00 00 00"
    answers["2100080000090000"] = "NO DATA"
    answers["220A000000000000"] = "05 E8 00 2F 31 40 00 00"
    report = await run(
        _config(addresses=(0x000007, 0x000008, 0x000009, 0x00000A)),
        AdapterTransport(answers),  # type: ignore[arg-type]
    )
    assert status_ok(report)
    assert report["outcomes"] == ["flow_control", "silence", "answered"]
    assert report["timeouts"] == ["ATST 0A", "ATST FF"]


def test_summary_names_the_windows_and_the_failure(
    capsys: pytest.CaptureFixture[str],
) -> None:
    report = new_report(_config())
    report.update(
        {
            "status": "no_answer",
            "outcomes": ["flow_control", "silence", "no_data"],
            "timeouts": ["ATST 0A", "ATST FF"],
            "values": [],
        }
    )
    _print_summary(report)
    printed = capsys.readouterr().out
    assert "FC → молчание → нет данных" in printed
    assert "40 мс, 1020 мс" in printed
    assert "статус: no_answer" in printed
