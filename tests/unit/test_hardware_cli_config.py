"""CLI-01 and CLI-11: local configuration and strict probe-report validation."""

import json
import os
import stat
import subprocess
from pathlib import Path
from typing import Any

import pytest
from test_hardware_cli_support import (
    DEFAULT_ADAPTER,
    KLINE_NAME,
    can_protocol,
    external_tempdir,
)

from subaru_mcp.hardware.config import (
    ConfigurationError,
    Operation,
    ProbeProtocol,
    _validate_output_path,
    parse_arguments,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def probe_report(
    host: str = "127.0.0.1",
    port: int = 35000,
    *,
    adapter: str = DEFAULT_ADAPTER,
    protocol: ProbeProtocol | None = None,
) -> dict[str, Any]:
    chosen = protocol if protocol is not None else can_protocol()
    return {
        "status": "ok",
        "adapter": adapter,
        "ecu_protocol": {
            "name": chosen.name,
            "code": chosen.code,
            "automatic": chosen.automatic,
            "family": chosen.family,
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


def write_probe(
    directory: Path,
    report: dict[str, Any] | bytes | None = None,
    *,
    name: str = "probe.json",
) -> Path:
    path = directory / name
    if isinstance(report, bytes):
        path.write_bytes(report)
    else:
        path.write_text(
            json.dumps(probe_report() if report is None else report),
            encoding="utf-8",
        )
    return path


def argv(
    operation: str,
    report: Path,
    output: Path,
    *,
    host: str = "127.0.0.1",
    port: str = "35000",
    timeout: str | None = None,
    confirm_read: bool = True,
    confirm_ssm: str | None = None,
) -> list[str]:
    result = [
        operation,
        "--host",
        host,
        "--port",
        port,
        "--probe-report",
        str(report),
        "--output",
        str(output),
    ]
    if timeout is not None:
        result += ["--timeout", timeout]
    if confirm_read:
        result.append("--confirm-read")
    if confirm_ssm is not None:
        result += ["--confirm-ssm", confirm_ssm]
    return result


def test_valid_configuration_and_defaults() -> None:
    with external_tempdir() as directory:
        report = write_probe(directory)
        output = directory / "result.json"
        config = parse_arguments(argv("inventory", report, output))
    assert config.operation is Operation.INVENTORY
    assert config.host == "127.0.0.1"
    assert config.port == 35000
    assert config.timeout == 5.0
    assert config.probe.adapter == DEFAULT_ADAPTER
    assert config.probe.protocol == can_protocol()
    assert config.output == output
    assert config.confirm_ssm is None


@pytest.mark.parametrize("operation", ["inventory", "snapshot"])
@pytest.mark.parametrize("timeout", ["0.001", "1", "30"])
def test_valid_loopback_operations_and_timeout_boundaries(
    operation: str, timeout: str
) -> None:
    with external_tempdir() as directory:
        report = write_probe(directory)
        config = parse_arguments(
            argv(operation, report, directory / "result.json", timeout=timeout)
        )
    assert config.timeout == float(timeout)


@pytest.mark.parametrize(
    "host",
    ["127.0.0.1", "10.0.0.1", "172.16.0.1", "172.31.255.254", "192.168.1.10"],
)
def test_valid_local_ipv4_hosts(host: str) -> None:
    with external_tempdir() as directory:
        report = write_probe(directory, probe_report(host=host))
        assert (
            parse_arguments(
                argv("inventory", report, directory / "result.json", host=host)
            ).host
            == host
        )


@pytest.mark.parametrize(
    "host",
    [
        "localhost",
        "::1",
        "127.000.000.001",
        "0.0.0.0",
        "8.8.8.8",
        "169.254.1.1",
        "127.0.0.1 ",
        "",
    ],
)
def test_invalid_hosts(host: str) -> None:
    with external_tempdir() as directory:
        report = write_probe(directory)
        with pytest.raises(ConfigurationError):
            parse_arguments(
                argv("inventory", report, directory / "result.json", host=host)
            )


@pytest.mark.parametrize(
    "port", ["0", "-1", "65536", "+1", "01", "1_0", "1.0", "abc", ""]
)
def test_invalid_ports(port: str) -> None:
    with external_tempdir() as directory:
        report = write_probe(directory)
        with pytest.raises(ConfigurationError):
            parse_arguments(
                argv("inventory", report, directory / "result.json", port=port)
            )


@pytest.mark.parametrize(
    "timeout", ["0", "-1", "30.0001", "nan", "inf", "-inf", "1_0", "", "1e999"]
)
def test_invalid_timeouts(timeout: str) -> None:
    with external_tempdir() as directory:
        report = write_probe(directory)
        with pytest.raises(ConfigurationError):
            parse_arguments(
                argv(
                    "inventory",
                    report,
                    directory / "result.json",
                    timeout=timeout,
                )
            )


def test_missing_confirm_read_is_rejected_before_any_connection() -> None:
    with external_tempdir() as directory:
        report = write_probe(directory)
        with pytest.raises(ConfigurationError):
            parse_arguments(
                argv(
                    "inventory",
                    report,
                    directory / "result.json",
                    confirm_read=False,
                )
            )


@pytest.mark.parametrize(
    "duplicate",
    [
        ["--host", "127.0.0.1"],
        ["--port", "35000"],
        ["--timeout", "5"],
        ["--confirm-read"],
        ["--output", "duplicate.json"],
    ],
)
def test_repeated_options_are_rejected(duplicate: list[str]) -> None:
    with external_tempdir() as directory:
        report = write_probe(directory)
        arguments = (
            argv("inventory", report, directory / "result.json", timeout="5")
            + duplicate
        )
        with pytest.raises(ConfigurationError):
            parse_arguments(arguments)


@pytest.mark.parametrize(
    "replacement",
    [
        ("--host", "--hos"),
        ("--port", "--por"),
        ("--confirm-read", "--confirm-rea"),
    ],
)
def test_option_abbreviations_are_rejected(replacement: tuple[str, str]) -> None:
    with external_tempdir() as directory:
        report = write_probe(directory)
        arguments = argv("inventory", report, directory / "result.json")
        index = arguments.index(replacement[0])
        arguments[index] = replacement[1]
        with pytest.raises(ConfigurationError):
            parse_arguments(arguments)


def test_unknown_option_and_extra_positional_are_rejected() -> None:
    with external_tempdir() as directory:
        report = write_probe(directory)
        valid = argv("inventory", report, directory / "result.json")
        with pytest.raises(ConfigurationError):
            parse_arguments(valid + ["--unexpected", "1"])
        with pytest.raises(ConfigurationError):
            parse_arguments(valid + ["extra"])
        with pytest.raises(ConfigurationError):
            parse_arguments(["unknown", *valid])


def test_existing_output_is_never_used_or_replaced() -> None:
    with external_tempdir() as directory:
        report = write_probe(directory)
        output = directory / "existing.json"
        output.write_text("sentinel", encoding="utf-8")
        with pytest.raises(ConfigurationError):
            parse_arguments(argv("inventory", report, output))
        assert output.read_text(encoding="utf-8") == "sentinel"


def test_output_inside_repository_and_relative_path_are_rejected() -> None:
    with external_tempdir() as directory:
        report = write_probe(directory)
        inside = REPO_ROOT / f"hardware-qa-output-{os.getpid()}.json"
        with pytest.raises(ConfigurationError):
            parse_arguments(
                argv("inventory", report, inside), repository_root=REPO_ROOT
            )
        assert not inside.exists()
        relative = Path("relative-hardware-qa-output.json")
        with pytest.raises(ConfigurationError):
            parse_arguments(argv("inventory", report, relative))
        assert not relative.exists()


def test_qa_evidence_is_the_only_place_inside_the_repository() -> None:
    """A subfolder of qa-evidence is not qa-evidence: the run sheet got this wrong.

    Called directly, not through parse_arguments: the probe-report path goes through
    Path.is_junction, which does not exist before 3.12, so on 3.11 the public path
    cannot be exercised at all.
    """
    with external_tempdir() as directory:
        root = Path(directory)
        evidence = root / "qa-evidence"
        nested = evidence / "qa03c"
        nested.mkdir(parents=True)
        allowed = evidence / "result.json"
        assert _validate_output_path(allowed, root) == allowed
        with pytest.raises(ConfigurationError):
            _validate_output_path(nested / "result.json", root)
        with pytest.raises(ConfigurationError):
            _validate_output_path(root / "result.json", root)


def test_output_parent_must_exist_and_be_a_directory() -> None:
    with external_tempdir() as directory:
        report = write_probe(directory)
        missing = directory / "missing" / "result.json"
        with pytest.raises(ConfigurationError):
            parse_arguments(argv("inventory", report, missing))
        parent_file = directory / "not-directory"
        parent_file.write_text("x", encoding="utf-8")
        with pytest.raises(ConfigurationError):
            parse_arguments(argv("inventory", report, parent_file / "result.json"))


def test_output_equal_to_input_is_rejected() -> None:
    with external_tempdir() as directory:
        report = write_probe(directory)
        with pytest.raises(ConfigurationError):
            parse_arguments(argv("inventory", report, report))
        assert report.exists()


def test_network_and_device_paths_are_rejected() -> None:
    with external_tempdir() as directory:
        report = write_probe(directory)
        for output in (
            Path(r"\\127.0.0.1\share\result.json"),
            Path(r"\\?\C:\hardware-qa\result.json"),
            Path(r"\\.\PIPE\hardware-qa"),
        ):
            with pytest.raises(ConfigurationError):
                parse_arguments(argv("inventory", report, output))


def test_output_symlink_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    with external_tempdir() as directory:
        report = write_probe(directory)
        output = directory / "symlink-destination.json"
        real_lstat = os.lstat

        def fake_lstat(
            path: os.PathLike[str] | str, *args: Any, **kwargs: Any
        ) -> os.stat_result:
            if Path(path) == output:
                return os.stat_result(
                    (
                        stat.S_IFLNK | 0o777,
                        0,
                        0,
                        1,
                        0,
                        0,
                        0,
                        0,
                        0,
                        0,
                    )
                )
            return real_lstat(path, *args, **kwargs)

        monkeypatch.setattr(os, "lstat", fake_lstat)
        with pytest.raises(ConfigurationError):
            parse_arguments(argv("inventory", report, output))


def test_output_junction_parent_is_rejected() -> None:
    if os.name != "nt":
        pytest.fail("This project targets local Windows NTFS paths")
    with external_tempdir() as directory:
        report = write_probe(directory)
        real = directory / "real"
        real.mkdir()
        junction = directory / "junction"
        created = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(junction), str(real)],
            capture_output=True,
            check=False,
        )
        if created.returncode != 0:
            pytest.fail("Cannot create local NTFS junction for the path test")
        with pytest.raises(ConfigurationError):
            parse_arguments(argv("inventory", report, junction / "result.json"))


@pytest.mark.parametrize(
    "protocol",
    [
        ProbeProtocol(KLINE_NAME, "3", True, "K-Line"),
        ProbeProtocol(KLINE_NAME, "4", True, "K-Line"),
        ProbeProtocol(KLINE_NAME, "5", True, "K-Line"),
    ],
)
def test_ssm_kline_configuration_requires_matching_confirmation(
    protocol: ProbeProtocol,
) -> None:
    with external_tempdir() as directory:
        report = write_probe(directory, probe_report(protocol=protocol))
        config = parse_arguments(
            argv(
                "ssm-id",
                report,
                directory / "result.json",
                confirm_ssm="kline",
            )
        )
    assert config.operation is Operation.SSM_ID
    assert config.confirm_ssm == "kline"


def test_ssm_can_configuration_requires_matching_confirmation() -> None:
    with external_tempdir() as directory:
        report = write_probe(directory)
        config = parse_arguments(
            argv("ssm-id", report, directory / "result.json", confirm_ssm="can")
        )
    assert config.confirm_ssm == "can"


@pytest.mark.parametrize(
    ("protocol", "confirmation"),
    [
        (ProbeProtocol("CAN", "6", True, "CAN"), "kline"),
        (ProbeProtocol("K-Line", "3", True, "K-Line"), "can"),
        (ProbeProtocol("CAN", "7", True, "CAN"), "can"),
        (ProbeProtocol("CAN", "8", True, "CAN"), "can"),
        (ProbeProtocol("CAN", "9", True, "CAN"), "can"),
        (ProbeProtocol("Other", "1", True, "Other"), "can"),
    ],
)
def test_incompatible_ssm_transport_is_rejected(
    protocol: ProbeProtocol, confirmation: str
) -> None:
    with external_tempdir() as directory:
        report = write_probe(directory, probe_report(protocol=protocol))
        with pytest.raises(ConfigurationError):
            parse_arguments(
                argv(
                    "ssm-id",
                    report,
                    directory / "result.json",
                    confirm_ssm=confirmation,
                )
            )


def test_ssm_confirmation_is_required_and_forbidden_for_obd() -> None:
    with external_tempdir() as directory:
        report = write_probe(directory)
        with pytest.raises(ConfigurationError):
            parse_arguments(argv("ssm-id", report, directory / "result.json"))
        with pytest.raises(ConfigurationError):
            parse_arguments(
                argv(
                    "inventory",
                    report,
                    directory / "result.json",
                    confirm_ssm="can",
                )
            )
        with pytest.raises(ConfigurationError):
            parse_arguments(
                argv(
                    "ssm-id",
                    report,
                    directory / "result.json",
                    confirm_ssm="CAN",
                )
            )


@pytest.mark.parametrize("operation", ["unknown", "inventory ", "SNAPSHOT", "ssm_id"])
def test_invalid_operation_is_rejected(operation: str) -> None:
    with external_tempdir() as directory:
        report = write_probe(directory)
        with pytest.raises(ConfigurationError):
            parse_arguments(
                argv(
                    operation,
                    report,
                    directory / "result.json",
                )
            )


def _mutations() -> list[tuple[str, Any]]:
    def change(path: tuple[str, ...], value: Any) -> Any:
        def apply(report: dict[str, Any]) -> None:
            current: Any = report
            for part in path[:-1]:
                current = current[part]
            current[path[-1]] = value

        return apply

    return [
        ("status not ok", change(("status",), "error")),
        ("extra top field", change(("error",), "private")),
        ("missing adapter", change(("adapter",), "")),
        ("endpoint host mismatch", change(("host",), "127.0.0.2")),
        ("endpoint port type", change(("port",), True)),
        ("endpoint port mismatch", change(("port",), 35001)),
        ("protocol empty name", change(("ecu_protocol", "name"), "")),
        ("protocol OK name", change(("ecu_protocol", "name"), "OK")),
        ("protocol code zero", change(("ecu_protocol", "code"), "0")),
        ("protocol family mismatch", change(("ecu_protocol", "family"), "K-Line")),
        ("protocol automatic type", change(("ecu_protocol", "automatic"), 1)),
        ("protocol extra field", change(("ecu_protocol", "extra"), True)),
        ("three steps", change(("steps",), probe_report()["steps"][:3])),
        ("wrong elapsed type", change(("steps", 0, "elapsed_ms"), True)),
        ("negative elapsed", change(("steps", 0, "elapsed_ms"), -0.1)),
        ("wrong response type", change(("steps", 0, "response"), "OK")),
        ("wrong ATE0 response", change(("steps", 1, "response"), ["OK", "OK"])),
        ("step extra field", change(("steps", 0, "extra"), "private")),
    ]


@pytest.mark.parametrize(
    ("label", "mutation"),
    _mutations(),
    ids=[item[0] for item in _mutations()],
)
def test_malformed_probe_report_fields_are_rejected(label: str, mutation: Any) -> None:
    del label
    report = probe_report()
    mutation(report)
    with external_tempdir() as directory:
        path = write_probe(directory, report)
        with pytest.raises(ConfigurationError):
            parse_arguments(argv("inventory", path, directory / "result.json"))


def test_duplicate_json_keys_are_rejected() -> None:
    text = json.dumps(probe_report())
    duplicate = text.replace('"status": "ok"', '"status": "ok", "status": "ok"', 1)
    with external_tempdir() as directory:
        path = write_probe(directory, duplicate.encode("utf-8"))
        with pytest.raises(ConfigurationError):
            parse_arguments(argv("inventory", path, directory / "result.json"))


@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
def test_non_finite_json_constants_are_rejected(constant: str) -> None:
    text = json.dumps(probe_report()).replace(
        '"elapsed_ms": 0.1', f'"elapsed_ms": {constant}', 1
    )
    with external_tempdir() as directory:
        path = write_probe(directory, text.encode("utf-8"))
        with pytest.raises(ConfigurationError):
            parse_arguments(argv("inventory", path, directory / "result.json"))


def test_invalid_utf8_json_array_and_incomplete_json_are_rejected() -> None:
    with external_tempdir() as directory:
        invalid_utf8 = write_probe(directory, b"\xff\xfe", name="utf8.json")
        array = write_probe(directory, b"[]", name="array.json")
        incomplete = write_probe(directory, b'{"status":', name="incomplete.json")
        for path in (invalid_utf8, array, incomplete):
            with pytest.raises(ConfigurationError):
                parse_arguments(argv("inventory", path, directory / "result.json"))


def test_oversized_probe_report_is_rejected_before_parsing() -> None:
    valid = json.dumps(probe_report()).encode("utf-8")
    with external_tempdir() as directory:
        path = write_probe(directory, valid + b" " * (65536 - len(valid) + 1))
        assert path.stat().st_size == 65537
        with pytest.raises(ConfigurationError):
            parse_arguments(argv("inventory", path, directory / "result.json"))


def test_probe_report_adapter_must_match_ati_step() -> None:
    report = probe_report()
    report["steps"][0]["response"] = ["DIFFERENT"]
    with external_tempdir() as directory:
        path = write_probe(directory, report)
        with pytest.raises(ConfigurationError):
            parse_arguments(argv("inventory", path, directory / "result.json"))


def test_step_commands_must_be_exact_order() -> None:
    report = probe_report()
    report["steps"][1]["command"], report["steps"][2]["command"] = (
        report["steps"][2]["command"],
        report["steps"][1]["command"],
    )
    with external_tempdir() as directory:
        path = write_probe(directory, report)
        with pytest.raises(ConfigurationError):
            parse_arguments(argv("inventory", path, directory / "result.json"))


def test_non_ok_step_response_is_rejected() -> None:
    report = probe_report()
    report["steps"][3]["response"] = ["ERROR"]
    with external_tempdir() as directory:
        path = write_probe(directory, report)
        with pytest.raises(ConfigurationError):
            parse_arguments(argv("inventory", path, directory / "result.json"))


def test_automatic_protocol_boolean_false_is_a_schema_value_not_a_type() -> None:
    protocol = ProbeProtocol("ISO 9141-2", "3", False, "K-Line")
    with external_tempdir() as directory:
        path = write_probe(directory, probe_report(protocol=protocol))
        config = parse_arguments(
            argv(
                "ssm-id",
                path,
                directory / "result.json",
                confirm_ssm="kline",
            )
        )
    assert config.probe.protocol.automatic is False


def test_probe_report_must_be_a_local_regular_file() -> None:
    with external_tempdir() as directory:
        output = directory / "result.json"
        with pytest.raises(ConfigurationError):
            parse_arguments(argv("inventory", directory, output))
        with pytest.raises(ConfigurationError):
            parse_arguments(argv("inventory", directory / "missing.json", output))


def _fake_symlink_stat() -> os.stat_result:
    return os.stat_result(
        (
            stat.S_IFLNK | 0o777,
            0,
            0,
            1,
            0,
            0,
            0,
            0,
            0,
            0,
        )
    )


def _below(path: Path, redirect: Path) -> bool:
    return redirect in path.parents


def _guard_redirected_tree(
    monkeypatch: pytest.MonkeyPatch,
    redirect: Path,
    *,
    forbid_read: bool,
) -> list[Path]:
    calls: list[Path] = []
    real_lstat = os.lstat
    real_exists = Path.exists
    real_resolve = Path.resolve
    real_lexists = os.path.lexists

    def guarded_lstat(
        path: os.PathLike[str] | str, *args: Any, **kwargs: Any
    ) -> os.stat_result:
        candidate = Path(path)
        calls.append(candidate)
        if candidate == redirect:
            return _fake_symlink_stat()
        if _below(candidate, redirect):
            raise AssertionError(f"descendant lstat accessed: {candidate}")
        return real_lstat(path, *args, **kwargs)

    def guarded_exists(path: Path, *args: Any, **kwargs: Any) -> bool:
        if _below(path, redirect):
            raise AssertionError(f"descendant exists accessed: {path}")
        return real_exists(path, *args, **kwargs)

    def guarded_resolve(path: Path, *args: Any, **kwargs: Any) -> Path:
        if _below(path, redirect):
            raise AssertionError(f"descendant resolve accessed: {path}")
        return real_resolve(path, *args, **kwargs)

    def guarded_lexists(path: os.PathLike[str] | str) -> bool:
        candidate = Path(path)
        if _below(candidate, redirect):
            raise AssertionError(f"descendant lexists accessed: {candidate}")
        return real_lexists(path)

    def guarded_read(path: Path) -> bytes:
        raise AssertionError(f"probe report opened: {path}")

    monkeypatch.setattr(os, "lstat", guarded_lstat)
    monkeypatch.setattr(Path, "exists", guarded_exists)
    monkeypatch.setattr(Path, "resolve", guarded_resolve)
    monkeypatch.setattr(os.path, "lexists", guarded_lexists)
    if forbid_read:
        monkeypatch.setattr("subaru_mcp.hardware.config._read_bounded", guarded_read)
    return calls


def _guard_invalid_ancestor(
    monkeypatch: pytest.MonkeyPatch, invalid: Path
) -> list[Path]:
    calls: list[Path] = []
    real_lstat = os.lstat
    real_exists = Path.exists
    real_resolve = Path.resolve
    real_lexists = os.path.lexists

    def guarded_lstat(
        path: os.PathLike[str] | str, *args: Any, **kwargs: Any
    ) -> os.stat_result:
        candidate = Path(path)
        calls.append(candidate)
        if _below(candidate, invalid):
            raise AssertionError(f"descendant lstat accessed: {candidate}")
        return real_lstat(path, *args, **kwargs)

    def guarded_exists(path: Path, *args: Any, **kwargs: Any) -> bool:
        if _below(path, invalid):
            raise AssertionError(f"descendant exists accessed: {path}")
        return real_exists(path, *args, **kwargs)

    def guarded_resolve(path: Path, *args: Any, **kwargs: Any) -> Path:
        if _below(path, invalid):
            raise AssertionError(f"descendant resolve accessed: {path}")
        return real_resolve(path, *args, **kwargs)

    def guarded_lexists(path: os.PathLike[str] | str) -> bool:
        candidate = Path(path)
        if _below(candidate, invalid):
            raise AssertionError(f"descendant lexists accessed: {candidate}")
        return real_lexists(path)

    monkeypatch.setattr(os, "lstat", guarded_lstat)
    monkeypatch.setattr(Path, "exists", guarded_exists)
    monkeypatch.setattr(Path, "resolve", guarded_resolve)
    monkeypatch.setattr(os.path, "lexists", guarded_lexists)
    return calls


def test_path_checks_are_root_first_for_probe_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with external_tempdir() as directory:
        redirect = directory / "redirect"
        artifacts = directory / "artifacts"
        artifacts.mkdir()
        fake_probe = redirect / "child" / "probe.json"
        output = artifacts / "result.json"
        with monkeypatch.context() as context:
            calls = _guard_redirected_tree(context, redirect, forbid_read=True)
            with pytest.raises(ConfigurationError):
                parse_arguments(argv("inventory", fake_probe, output))
            assert calls[-1] == redirect
            assert calls.count(redirect) == 1
            assert all(not _below(path, redirect) for path in calls)
        assert not output.exists()
        assert list(artifacts.iterdir()) == []


def test_path_checks_are_root_first_for_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with external_tempdir() as directory:
        redirect = directory / "redirect"
        normal = directory / "normal"
        normal.mkdir()
        probe = write_probe(normal)
        artifacts = directory / "artifacts"
        artifacts.mkdir()
        fake_output = redirect / "child" / "result.json"
        with monkeypatch.context() as context:
            calls = _guard_redirected_tree(context, redirect, forbid_read=True)
            with pytest.raises(ConfigurationError):
                parse_arguments(argv("inventory", probe, fake_output))
            assert calls[-1] == redirect
            assert calls.count(redirect) == 1
            assert all(not _below(path, redirect) for path in calls)
        assert not fake_output.exists()
        assert list(artifacts.iterdir()) == []


def test_regular_directory_with_absent_output_remains_valid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with external_tempdir() as directory:
        redirect = directory / "redirect"
        normal = directory / "normal"
        normal.mkdir()
        probe = write_probe(normal)
        output = normal / "result.json"
        with monkeypatch.context() as context:
            calls = _guard_redirected_tree(context, redirect, forbid_read=False)
            config = parse_arguments(argv("inventory", probe, output))
            assert config.output == output
            assert redirect not in calls
            assert all(not _below(path, redirect) for path in calls)
        assert not output.exists()


@pytest.mark.parametrize("target", ["probe", "output"])
@pytest.mark.parametrize("kind", ["missing", "file"])
def test_path_checks_stop_at_invalid_ancestor_before_descendants(
    monkeypatch: pytest.MonkeyPatch, target: str, kind: str
) -> None:
    with external_tempdir() as directory:
        controls = directory / "controls"
        artifacts = directory / "artifacts"
        controls.mkdir()
        artifacts.mkdir()
        invalid = directory / "invalid"
        if kind == "file":
            invalid.write_text("synthetic control", encoding="utf-8")
        valid_probe = write_probe(controls)
        if target == "probe":
            probe = invalid / "child" / "probe.json"
            output = artifacts / "result.json"
        else:
            probe = valid_probe
            output = invalid / "child" / "result.json"
        with monkeypatch.context() as context:
            calls = _guard_invalid_ancestor(context, invalid)
            with pytest.raises(ConfigurationError):
                parse_arguments(argv("inventory", probe, output))
            assert calls[-1] == invalid
            assert calls.count(invalid) == 1
            assert all(not _below(path, invalid) for path in calls)
        assert not output.exists()
        assert list(artifacts.iterdir()) == []


CAN_OPERATIONS = [
    ("inventory", None),
    ("snapshot", None),
    ("ssm-id", "can"),
]
KLINE_OPERATIONS = [
    ("inventory", None),
    ("snapshot", None),
    ("ssm-id", "kline"),
]


@pytest.mark.parametrize("operation,confirm", CAN_OPERATIONS)
@pytest.mark.parametrize(
    "name",
    [
        "ISO 9141-2",
        "ISO 14230-4",
        "AUTO: ISO 9141-2",
        "auto - iso 14230-4",
    ],
)
def test_known_kline_name_is_rejected_for_can_code(
    operation: str, confirm: str | None, name: str
) -> None:
    with external_tempdir() as directory:
        probe = write_probe(
            directory,
            probe_report(protocol=ProbeProtocol(name, "6", True, "CAN")),
        )
        output = directory / "result.json"
        with pytest.raises(ConfigurationError):
            parse_arguments(
                argv(
                    operation,
                    probe,
                    output,
                    confirm_ssm=confirm,
                )
            )
        assert not output.exists()


@pytest.mark.parametrize("operation,confirm", CAN_OPERATIONS)
def test_only_changing_contradictory_name_restores_can_configuration(
    operation: str, confirm: str | None
) -> None:
    with external_tempdir() as directory:
        bad = write_probe(
            directory,
            probe_report(protocol=ProbeProtocol("ISO 9141-2", "6", True, "CAN")),
            name="bad.json",
        )
        good = write_probe(
            directory,
            probe_report(
                protocol=ProbeProtocol("ISO 15765-4 (CAN 11/500)", "6", True, "CAN")
            ),
            name="good.json",
        )
        output = directory / "result.json"
        with pytest.raises(ConfigurationError):
            parse_arguments(argv(operation, bad, output, confirm_ssm=confirm))
        config = parse_arguments(argv(operation, good, output, confirm_ssm=confirm))
        assert config.probe.protocol.name == "ISO 15765-4 (CAN 11/500)"
        assert config.probe.protocol.code == "6"
        assert config.probe.protocol.family == "CAN"


@pytest.mark.parametrize("code", ["3", "4", "5"])
@pytest.mark.parametrize("operation,confirm", KLINE_OPERATIONS)
def test_known_can_name_is_rejected_for_kline_codes(
    code: str, operation: str, confirm: str | None
) -> None:
    with external_tempdir() as directory:
        probe = write_probe(
            directory,
            probe_report(
                protocol=ProbeProtocol("ISO 15765-4 (CAN 11/500)", code, True, "K-Line")
            ),
        )
        output = directory / "result.json"
        with pytest.raises(ConfigurationError):
            parse_arguments(argv(operation, probe, output, confirm_ssm=confirm))
        assert not output.exists()


@pytest.mark.parametrize("code", ["3", "4", "5"])
def test_kline_positive_pair_changes_only_the_name(code: str) -> None:
    with external_tempdir() as directory:
        bad = write_probe(
            directory,
            probe_report(
                protocol=ProbeProtocol("ISO 15765-4 (CAN 11/500)", code, True, "K-Line")
            ),
            name="bad.json",
        )
        good = write_probe(
            directory,
            probe_report(protocol=ProbeProtocol("ISO 14230-4", code, True, "K-Line")),
            name="good.json",
        )
        output = directory / "result.json"
        with pytest.raises(ConfigurationError):
            parse_arguments(argv("ssm-id", bad, output, confirm_ssm="kline"))
        config = parse_arguments(argv("ssm-id", good, output, confirm_ssm="kline"))
        assert config.probe.protocol.code == code
        assert config.probe.protocol.family == "K-Line"


@pytest.mark.parametrize("code", ["1", "2", "A", "C"])
@pytest.mark.parametrize("operation", ["inventory", "snapshot"])
def test_known_family_marker_is_rejected_for_other_code(
    code: str, operation: str
) -> None:
    with external_tempdir() as directory:
        probe = write_probe(
            directory,
            probe_report(protocol=ProbeProtocol("ISO 9141-2", code, True, "Other")),
        )
        output = directory / "result.json"
        with pytest.raises(ConfigurationError):
            parse_arguments(argv(operation, probe, output))
        assert not output.exists()


@pytest.mark.parametrize(
    "code,family,operation,confirm",
    [
        ("6", "CAN", "inventory", None),
        ("6", "CAN", "ssm-id", "can"),
        ("3", "K-Line", "inventory", None),
        ("3", "K-Line", "ssm-id", "kline"),
        ("1", "Other", "inventory", None),
    ],
)
def test_unknown_vendor_name_does_not_select_transport(
    code: str, family: str, operation: str, confirm: str | None
) -> None:
    name = "Vendor Diagnostic Protocol v9"
    with external_tempdir() as directory:
        probe = write_probe(
            directory,
            probe_report(protocol=ProbeProtocol(name, code, True, family)),
        )
        output = directory / "result.json"
        config = parse_arguments(argv(operation, probe, output, confirm_ssm=confirm))
        assert config.probe.protocol.name == name
        assert config.probe.protocol.code == code
        assert config.probe.protocol.family == family


@pytest.mark.parametrize(
    "name,code,family,operation,confirm",
    [
        ("  iso   15765-4   (can 11/500) ", "6", "CAN", "inventory", None),
        ("AUTO: iso 9141 - 2", "3", "K-Line", "ssm-id", "kline"),
        ("auto - ISO 14230-4 (KWP FAST)", "4", "K-Line", "inventory", None),
        ("AUTO, ISO 15765-4", "6", "CAN", "ssm-id", "can"),
    ],
)
def test_known_protocol_names_tolerate_case_spaces_and_auto_prefix(
    name: str,
    code: str,
    family: str,
    operation: str,
    confirm: str | None,
) -> None:
    with external_tempdir() as directory:
        probe = write_probe(
            directory,
            probe_report(protocol=ProbeProtocol(name, code, True, family)),
        )
        output = directory / "result.json"
        config = parse_arguments(argv(operation, probe, output, confirm_ssm=confirm))
        assert config.probe.protocol.name == name
        assert config.probe.protocol.code == code
        assert config.probe.protocol.family == family


@pytest.mark.parametrize(
    "name",
    [
        "MYISO 9141-2",
        "ISO 9141-20 adapter",
        "ISO 15765-40 module",
        "XISO 14230-4",
        "ISO 14230-40",
    ],
)
def test_marker_boundaries_do_not_match_inside_vendor_tokens(name: str) -> None:
    with external_tempdir() as directory:
        probe = write_probe(
            directory,
            probe_report(protocol=ProbeProtocol(name, "6", True, "CAN")),
        )
        config = parse_arguments(argv("inventory", probe, directory / "result.json"))
        assert config.probe.protocol.name == name


@pytest.mark.parametrize(
    "code,family,operation,confirm",
    [
        ("6", "CAN", "inventory", None),
        ("6", "CAN", "ssm-id", "can"),
        ("3", "K-Line", "inventory", None),
        ("3", "K-Line", "ssm-id", "kline"),
    ],
)
def test_ambiguous_family_markers_are_rejected_without_priority(
    code: str, family: str, operation: str, confirm: str | None
) -> None:
    name = "ISO 15765-4 (CAN 11/500) / ISO 9141-2"
    with external_tempdir() as directory:
        probe = write_probe(
            directory,
            probe_report(protocol=ProbeProtocol(name, code, True, family)),
        )
        output = directory / "result.json"
        with pytest.raises(ConfigurationError):
            parse_arguments(argv(operation, probe, output, confirm_ssm=confirm))
        assert not output.exists()


@pytest.mark.parametrize(
    "code,family,operation,confirm",
    [
        ("A6", "CAN", "inventory", None),
        ("A6", "CAN", "snapshot", None),
        ("A6", "CAN", "ssm-id", "can"),
        ("A3", "K-Line", "inventory", None),
        ("A3", "K-Line", "snapshot", None),
        ("A1", "Other", "inventory", None),
        ("A1", "Other", "snapshot", None),
        ("AA", "Other", "inventory", None),
        ("AA", "Other", "snapshot", None),
    ],
)
def test_prefixed_raw_atdpn_code_is_rejected_in_local_report(
    code: str, family: str, operation: str, confirm: str | None
) -> None:
    with external_tempdir() as directory:
        name = {
            "A6": "ISO 15765-4 (CAN 11/500)",
            "A3": "ISO 9141-2",
        }.get(code, "Vendor Diagnostic Protocol v9")
        probe = write_probe(
            directory,
            probe_report(protocol=ProbeProtocol(name, code, True, family)),
        )
        output = directory / "result.json"
        with pytest.raises(ConfigurationError):
            parse_arguments(argv(operation, probe, output, confirm_ssm=confirm))
        assert not output.exists()
