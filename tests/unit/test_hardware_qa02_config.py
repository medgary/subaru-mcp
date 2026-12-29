"""Q2-01–Q2-05 and Q2-07 local contracts for Hardware QA-02."""

from __future__ import annotations

import json
import os
import stat
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from hardware_qa02_support import (
    RUN_ID,
    SSM_ID,
    can_protocol,
    capabilities,
    external_tempdir,
    identity_report_dict,
    make_identity,
    probe_report_dict,
    qa02_args,
    sha256_file,
    write_identity,
    write_probe,
)

from subaru_mcp.hardware_qa02.config import (
    ConfigurationError,
    HelpRequested,
    parse_arguments,
    render_help,
)
from subaru_mcp.hardware_qa02.profiles import PROFILE_BY_OPERATION, Operation
from subaru_mcp.registry.capability import CapabilityStatus
from subaru_mcp.registry.ssm_resolver import resolve_ssm

REPO_ROOT = Path(__file__).resolve().parents[2]


def _files(directory: Path, *, port: int = 35000) -> tuple[Path, Path, str, Path]:
    probe = write_probe(directory, port)
    identity = write_identity(directory)
    return probe, identity, sha256_file(identity), directory / "out.json"


def _write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value), encoding="utf-8")


def _set_path(report: dict[str, Any], path: tuple[Any, ...], value: Any) -> None:
    target: Any = report
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value


@pytest.mark.parametrize("flag", ["-hh", "-hhh"])
def test_grouped_help_blocks_preflight_and_tcp(
    flag: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from subaru_mcp.hardware_qa02 import cli

    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("unexpected publication or TCP")

    monkeypatch.setattr(cli.PreparedPublication, "prepare", forbidden)
    monkeypatch.setattr(cli, "TcpTransport", forbidden)
    with external_tempdir() as directory:
        probe, identity, digest, output = _files(directory)
        args = qa02_args(
            Operation.ROUGHNESS_4,
            port=35000,
            probe_report=probe,
            identity_report=identity,
            identity_sha256=digest,
            output=output,
        )
        assert cli.main([*args, flag]) == 2
        assert not output.exists()


def test_help_is_exactly_single_help_switch() -> None:
    with pytest.raises(HelpRequested):
        parse_arguments(["--help"])
    with pytest.raises(HelpRequested):
        parse_arguments(["-h"])
    with pytest.raises(ConfigurationError):
        parse_arguments(["--help", "roughness-4"])
    with pytest.raises(ConfigurationError):
        parse_arguments(["roughness-4", "--help"])
    help_text = render_help()
    assert "hardware_qa02" in help_text
    assert "roughness-4" in help_text
    assert "HW-11" in help_text
    assert "--identity-sha256" in help_text


@pytest.mark.parametrize("operation", list(Operation))
def test_valid_arguments_all_five_operations(operation: Operation) -> None:
    with external_tempdir() as directory:
        probe, identity, digest, output = _files(directory)
        profile = PROFILE_BY_OPERATION[operation]
        args = qa02_args(
            operation,
            port=35000,
            probe_report=probe,
            identity_report=identity,
            identity_sha256=digest.lower(),
            output=output,
            confirm_idle=profile.engine_state == "idle",
        )
        config = parse_arguments(args)
        assert config.operation is operation
        assert config.stage == profile.stage
        assert config.profile is profile
        assert config.host == "127.0.0.1"
        assert config.port == 35000
        assert config.timeout == 5.0
        assert config.reference.identity.ssm_id == SSM_ID
        assert config.policy.registry.definitions()
        assert config.output == output
        assert not output.exists()
        assert config.probe.adapter == "ELM327 v1.5"
        assert config.probe.protocol == can_protocol()
        assert config.reference.protocol == can_protocol()
        assert config.reference.run_id == RUN_ID
        assert len(config.reference.sha256) == 64


def test_timeout_and_hash_accept_documented_forms() -> None:
    with external_tempdir() as directory:
        probe, identity, digest, output = _files(directory)
        args = qa02_args(
            Operation.ROUGHNESS_4,
            port=35000,
            probe_report=probe,
            identity_report=identity,
            identity_sha256=digest,
            output=output,
            timeout="0.25",
        )
        config = parse_arguments(args)
        assert config.timeout == 0.25
        uppercase = list(args)
        uppercase[uppercase.index("--identity-sha256") + 1] = digest.upper()
        assert parse_arguments(uppercase).reference.sha256 == digest.lower()


def test_help_does_not_read_or_create_files(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(HelpRequested):
        parse_arguments(["--help"])
    assert render_help()


@pytest.mark.parametrize(
    "mutation",
    [
        "missing-confirm-read",
        "duplicate-confirm-read",
        "missing-confirm-ssm",
        "wrong-confirm-ssm",
        "uppercase-confirm-ssm",
        "missing-confirm-stage",
        "wrong-stage",
        "duplicate-confirm-stage",
        "confirm-idle-on-timing",
        "missing-confirm-idle",
        "duplicate-confirm-idle",
        "duplicate-host",
        "duplicate-port",
        "duplicate-timeout",
        "duplicate-identity-sha",
        "unknown-option",
        "abbreviated-option",
        "extra-positional",
        "missing-operation",
        "two-operations",
    ],
)
def test_invalid_argument_surface_is_rejected(mutation: str) -> None:
    with external_tempdir() as directory:
        probe, identity, digest, output = _files(directory)
        idle = mutation in {"missing-confirm-idle", "duplicate-confirm-idle"}
        operation = Operation.IDLE if idle else Operation.ROUGHNESS_4
        base = qa02_args(
            operation,
            port=35000,
            probe_report=probe,
            identity_report=identity,
            identity_sha256=digest,
            output=output,
            confirm_idle=mutation == "duplicate-confirm-idle",
        )
        if mutation == "missing-confirm-read":
            base.remove("--confirm-read")
        elif mutation == "duplicate-confirm-read":
            base.append("--confirm-read")
        elif mutation == "missing-confirm-ssm":
            index = base.index("--confirm-ssm")
            del base[index : index + 2]
        elif mutation == "wrong-confirm-ssm":
            base[base.index("--confirm-ssm") + 1] = "kline"
        elif mutation == "uppercase-confirm-ssm":
            base[base.index("--confirm-ssm") + 1] = "CAN"
        elif mutation == "missing-confirm-stage":
            index = base.index("--confirm-stage")
            del base[index : index + 2]
        elif mutation == "wrong-stage":
            base[base.index("--confirm-stage") + 1] = "HW-08"
        elif mutation == "duplicate-confirm-stage":
            base += ["--confirm-stage", "HW-07"]
        elif mutation == "confirm-idle-on-timing":
            base = qa02_args(
                Operation.TIMING,
                port=35000,
                probe_report=probe,
                identity_report=identity,
                identity_sha256=digest,
                output=output,
                confirm_idle=True,
            )
        elif mutation == "missing-confirm-idle":
            base = [item for item in base if item != "--confirm-idle"]
        elif mutation == "duplicate-confirm-idle":
            base.append("--confirm-idle")
        elif mutation == "duplicate-host":
            base += ["--host", "127.0.0.1"]
        elif mutation == "duplicate-port":
            base += ["--port", "35000"]
        elif mutation == "duplicate-timeout":
            base += ["--timeout", "5", "--timeout", "5"]
        elif mutation == "duplicate-identity-sha":
            base += ["--identity-sha256", digest]
        elif mutation == "unknown-option":
            base.append("--unknown")
        elif mutation == "abbreviated-option":
            index = base.index("--confirm-read")
            base[index] = "--confirm-rea"
        elif mutation == "extra-positional":
            base.append("extra")
        elif mutation == "missing-operation":
            base = base[1:]
        elif mutation == "two-operations":
            base = [base[0], base[0], *base[1:]]
        with pytest.raises(ConfigurationError):
            parse_arguments(base)


@pytest.mark.parametrize(
    "host",
    ["", "localhost", "127.0.0.01", "127.000.000.001", "8.8.8.8", "::1", " 127.0.0.1"],
)
def test_invalid_hosts_are_rejected(host: str) -> None:
    with external_tempdir() as directory:
        probe, identity, digest, output = _files(directory)
        args = qa02_args(
            Operation.ROUGHNESS_4,
            port=35000,
            probe_report=probe,
            identity_report=identity,
            identity_sha256=digest,
            output=output,
            host=host,
        )
        with pytest.raises(ConfigurationError):
            parse_arguments(args)


@pytest.mark.parametrize("port", ["0", "65536", "01", "-1", "abc", ""])
def test_invalid_ports_are_rejected(port: str) -> None:
    with external_tempdir() as directory:
        probe, identity, digest, output = _files(directory)
        args = qa02_args(
            Operation.ROUGHNESS_4,
            port=35000,
            probe_report=probe,
            identity_report=identity,
            identity_sha256=digest,
            output=output,
        )
        args[args.index("--port") + 1] = port
        with pytest.raises(ConfigurationError):
            parse_arguments(args)


@pytest.mark.parametrize("timeout", ["0", "-1", "30.0001", "nan", "inf", "abc", ""])
def test_invalid_timeouts_are_rejected(timeout: str) -> None:
    with external_tempdir() as directory:
        probe, identity, digest, output = _files(directory)
        args = qa02_args(
            Operation.ROUGHNESS_4,
            port=35000,
            probe_report=probe,
            identity_report=identity,
            identity_sha256=digest,
            output=output,
            timeout=timeout,
        )
        with pytest.raises(ConfigurationError):
            parse_arguments(args)


@pytest.mark.parametrize(
    "digest",
    ["a" * 63, "a" * 65, "g" * 64, "", "0x" + "a" * 64, "a" * 32],
)
def test_invalid_identity_digest_is_rejected(digest: str) -> None:
    with external_tempdir() as directory:
        probe, identity, _real_digest, output = _files(directory)
        args = qa02_args(
            Operation.ROUGHNESS_4,
            port=35000,
            probe_report=probe,
            identity_report=identity,
            identity_sha256=digest,
            output=output,
        )
        with pytest.raises(ConfigurationError):
            parse_arguments(args)


def _probe_mutations() -> list[tuple[str, Callable[[dict[str, Any]], None]]]:
    return [
        ("status", lambda r: r.update(status="error")),
        ("adapter", lambda r: r.update(adapter="")),
        ("endpoint", lambda r: r.update(port=35001)),
        ("protocol-code-A6", lambda r: r["ecu_protocol"].update(code="A6")),
        ("protocol-code-7", lambda r: r["ecu_protocol"].update(code="7")),
        ("protocol-family", lambda r: r["ecu_protocol"].update(family="K-Line")),
        ("protocol-name", lambda r: r["ecu_protocol"].update(name="ISO 9141-2")),
        ("protocol-automatic", lambda r: r["ecu_protocol"].update(automatic="true")),
        ("steps-length", lambda r: r["steps"].pop()),
        ("steps-order", lambda r: r["steps"].reverse()),
        (
            "steps-ati-response",
            lambda r: r["steps"][0].update(response=["ELM327 v1.6"]),
        ),
        ("steps-ok-response", lambda r: r["steps"][1].update(response=["OK "])),
        ("steps-elapsed-bool", lambda r: r["steps"][0].update(elapsed_ms=True)),
        ("steps-elapsed-negative", lambda r: r["steps"][0].update(elapsed_ms=-1)),
        ("extra-top-key", lambda r: r.update(extra=True)),
    ]


@pytest.mark.parametrize(
    ("name", "mutate"),
    _probe_mutations(),
    ids=[item[0] for item in _probe_mutations()],
)
def test_strict_b_rejects_invalid_evidence(
    name: str, mutate: Callable[[dict[str, Any]], None]
) -> None:
    del name
    with external_tempdir() as directory:
        probe = write_probe(directory, 35000)
        identity = write_identity(directory)
        value = json.loads(probe.read_text(encoding="utf-8"))
        mutate(value)
        _write_json(probe, value)
        args = qa02_args(
            Operation.ROUGHNESS_4,
            port=35000,
            probe_report=probe,
            identity_report=identity,
            identity_sha256=sha256_file(identity),
            output=directory / "out.json",
        )
        with pytest.raises(ConfigurationError):
            parse_arguments(args)


def test_strict_b_rejects_duplicate_and_nonfinite_json() -> None:
    with external_tempdir() as directory:
        identity = write_identity(directory)
        args_base = qa02_args(
            Operation.ROUGHNESS_4,
            port=35000,
            probe_report=directory / "B.json",
            identity_report=identity,
            identity_sha256=sha256_file(identity),
            output=directory / "out.json",
        )
        original = probe_report_dict(35000)
        text = json.dumps(original)
        duplicate = text.replace('"status": "ok"', '"status": "ok", "status": "ok"', 1)
        (directory / "B.json").write_text(duplicate, encoding="utf-8")
        with pytest.raises(ConfigurationError):
            parse_arguments(args_base)
        nonfinite = text.replace('"elapsed_ms": 0.1', '"elapsed_ms": NaN', 1)
        (directory / "B.json").write_text(nonfinite, encoding="utf-8")
        with pytest.raises(ConfigurationError):
            parse_arguments(args_base)


@pytest.mark.parametrize(
    "key",
    list(identity_report_dict().keys()),
)
def test_reference_report_rejects_each_missing_top_level_field(key: str) -> None:
    with external_tempdir() as directory:
        probe = write_probe(directory, 35000)
        report = identity_report_dict()
        del report[key]
        identity = write_identity(directory, report=report)
        args = qa02_args(
            Operation.ROUGHNESS_4,
            port=35000,
            probe_report=probe,
            identity_report=identity,
            identity_sha256=sha256_file(identity),
            output=directory / "out.json",
        )
        with pytest.raises(ConfigurationError):
            parse_arguments(args)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("schema_version",), "hardware-qa/2"),
        (("operation",), "snapshot"),
        (("status",), "partial"),
        (("last_phase",), "ssm_initialize"),
        (("error_code",), "protocol_error"),
        (("cleanup_error",), "cleanup_failed"),
        (("obd",), {}),
        (("run_id",), RUN_ID.upper()),
        (("started_utc",), "2026-01-01T00:00:00+00:00"),
        (("ended_utc",), "2025-12-31T23:59:59.000000Z"),
        (("elapsed_ms",), True),
        (("elapsed_ms",), -1.0),
        (("protocol", "confirmed"), {"code": "6", "automatic": True, "family": "CAN"}),
        (("protocol", "probe", "code"), "7"),
        (("protocol", "probe", "family"), "K-Line"),
        (("protocol", "probe", "automatic"), False),
        (("protocol", "probe", "extra"), "x"),
        (("steps", 4, "command"), "ssm_initialize"),
        (("steps", 0, "command"), "ATE0"),
        (("steps", 0, "status"), "error"),
        (("steps", 0, "error_code"), "timeout"),
        (("steps", 0, "completed_utc"), "not-a-time"),
        (("steps", 0, "elapsed_ms"), -1),
        (("steps", 0, "elapsed_ms"), True),
        (("steps", 4, "phase"), "ATI"),
        (("ssm", "transport"), "kline"),
        (("ssm", "ssm_id"), SSM_ID.hex().upper()),
        (("ssm", "ssm_id"), "a1b2"),
        (("ssm", "ssm_id"), "a1b2cg"),
        (("ssm", "rom_id"), "001122334455"),
        (("ssm", "capabilities"), "00" * 95),
        (("ssm", "capabilities"), "AA" * 96),
        (("ssm", "capabilities"), "zz" * 96),
        (("ssm", "capabilities_length"), 95),
        (("ssm", "capabilities_length"), True),
        (("ssm", "measured_utc"), "not-a-time"),
        (("ssm", "elapsed_ms"), -1),
        (("ssm", "elapsed_ms"), True),
        (("ssm", "extra"), None),
        (("steps", 0, "extra"), None),
    ],
)
def test_reference_report_rejects_schema_corruption(
    path: tuple[Any, ...], value: Any
) -> None:
    with external_tempdir() as directory:
        probe = write_probe(directory, 35000)
        report = identity_report_dict()
        _set_path(report, path, value)
        identity = write_identity(directory, report=report)
        args = qa02_args(
            Operation.ROUGHNESS_4,
            port=35000,
            probe_report=probe,
            identity_report=identity,
            identity_sha256=sha256_file(identity),
            output=directory / "out.json",
        )
        with pytest.raises(ConfigurationError):
            parse_arguments(args)


def test_reference_report_rejects_steps_length_extra_and_missing_nested_keys() -> None:
    cases: list[Callable[[dict[str, Any]], None]] = [
        lambda r: r["steps"].pop(),
        lambda r: r["steps"].extend([r["steps"][-1]]),
        lambda r: r["steps"][0].pop("phase"),
        lambda r: r["protocol"].pop("probe"),
        lambda r: r["protocol"]["probe"].pop("code"),
        lambda r: r["ssm"].pop("capabilities_length"),
        lambda r: r.update(extra=True),
    ]
    for mutate in cases:
        with external_tempdir() as directory:
            probe = write_probe(directory, 35000)
            report = identity_report_dict()
            mutate(report)
            identity = write_identity(directory, report=report)
            args = qa02_args(
                Operation.ROUGHNESS_4,
                port=35000,
                probe_report=probe,
                identity_report=identity,
                identity_sha256=sha256_file(identity),
                output=directory / "out.json",
            )
            with pytest.raises(ConfigurationError):
                parse_arguments(args)


def test_reference_report_rejects_hash_mismatch_duplicate_keys_nonutf8_and_oversize() -> (
    None
):
    with external_tempdir() as directory:
        probe = write_probe(directory, 35000)
        identity = write_identity(directory)
        base_args = qa02_args(
            Operation.ROUGHNESS_4,
            port=35000,
            probe_report=probe,
            identity_report=identity,
            identity_sha256=sha256_file(identity),
            output=directory / "out.json",
        )
        wrong = list(base_args)
        wrong[wrong.index("--identity-sha256") + 1] = "0" * 64
        with pytest.raises(ConfigurationError):
            parse_arguments(wrong)

        original = identity.read_bytes()
        duplicate = original.replace(
            b'"status": "ok"', b'"status": "ok", "status": "ok"', 1
        )
        identity.write_bytes(duplicate)
        args = list(base_args)
        args[args.index("--identity-sha256") + 1] = sha256_file(identity)
        with pytest.raises(ConfigurationError):
            parse_arguments(args)

        nonfinite = original.replace(b'"elapsed_ms": 1000.0', b'"elapsed_ms": NaN', 1)
        identity.write_bytes(nonfinite)
        args[args.index("--identity-sha256") + 1] = sha256_file(identity)
        with pytest.raises(ConfigurationError):
            parse_arguments(args)

        identity.write_bytes(b'{"schema_version": "\\xff"}')
        args[args.index("--identity-sha256") + 1] = sha256_file(identity)
        with pytest.raises(ConfigurationError):
            parse_arguments(args)

        oversized = original + b" " * 70000
        identity.write_bytes(oversized)
        args[args.index("--identity-sha256") + 1] = sha256_file(identity)
        with pytest.raises(ConfigurationError):
            parse_arguments(args)


def test_reference_report_rejects_wrong_protocol_and_missing_capability() -> None:
    with external_tempdir() as directory:
        probe = write_probe(directory, 35000)
        for report in (
            identity_report_dict(
                protocol={"code": "6", "automatic": False, "family": "CAN"}
            ),
            identity_report_dict(identity=make_identity(caps=capabilities(p69=False))),
        ):
            identity = write_identity(directory, report=report)
            args = qa02_args(
                Operation.ROUGHNESS_ALL,
                port=35000,
                probe_report=probe,
                identity_report=identity,
                identity_sha256=sha256_file(identity),
                output=directory / "out.json",
            )
            with pytest.raises(ConfigurationError):
                parse_arguments(args)
        p70_only = identity_report_dict(
            identity=make_identity(
                caps=capabilities(
                    p63=False,
                    p64=False,
                    p69=False,
                    p1=False,
                    p2=False,
                    p3=False,
                    p4=False,
                )
            )
        )
        identity = write_identity(directory, name="p70.json", report=p70_only)
        args = qa02_args(
            Operation.ROUGHNESS_4,
            port=35000,
            probe_report=probe,
            identity_report=identity,
            identity_sha256=sha256_file(identity),
            output=directory / "out.json",
        )
        assert parse_arguments(args).operation is Operation.ROUGHNESS_4


def test_support_bits_use_current_resolver_and_reference_identity() -> None:
    identity = make_identity(caps=capabilities())
    for identifier in ("p70", "p63", "p64", "p69", "p1", "p2", "p3", "p4"):
        item = next(
            definition
            for definition in __import__(
                "subaru_mcp.hardware_qa02.catalog", fromlist=["TRUSTED_BY_ID"]
            ).TRUSTED_BY_ID.values()
            if definition.id == identifier
        )
        assert resolve_ssm(item, identity).status is CapabilityStatus.SUPPORTED


def test_paths_reject_existing_output_missing_parent_relative_and_network() -> None:
    with external_tempdir() as directory:
        probe, identity, digest, output = _files(directory)
        output.write_text("existing", encoding="utf-8")
        args = qa02_args(
            Operation.ROUGHNESS_4,
            port=35000,
            probe_report=probe,
            identity_report=identity,
            identity_sha256=digest,
            output=output,
        )
        with pytest.raises(ConfigurationError):
            parse_arguments(args)
        output.unlink()
        missing = directory / "missing" / "out.json"
        args[args.index("--output") + 1] = str(missing)
        with pytest.raises(ConfigurationError):
            parse_arguments(args)
        relative = list(args)
        relative[relative.index("--output") + 1] = "relative.json"
        with pytest.raises(ConfigurationError):
            parse_arguments(relative)
        for bad in (r"\\127.0.0.1\share\out.json", r"\\?\C:\qa02\out.json"):
            network = list(args)
            network[network.index("--output") + 1] = bad
            with pytest.raises(ConfigurationError):
                parse_arguments(network)


def test_inputs_inside_repository_and_output_inside_repository_are_rejected() -> None:
    with external_tempdir() as directory:
        fake_repo = directory / "repo"
        work = directory / "work"
        fake_repo.mkdir()
        work.mkdir()
        probe = write_probe(fake_repo, 35000)
        identity = write_identity(fake_repo)
        args = qa02_args(
            Operation.ROUGHNESS_4,
            port=35000,
            probe_report=probe,
            identity_report=identity,
            identity_sha256=sha256_file(identity),
            output=work / "out.json",
        )
        with pytest.raises(ConfigurationError):
            parse_arguments(args, repository_root=fake_repo)

        outside_probe = write_probe(work, 35000)
        outside_identity = write_identity(work, name="identity.json")
        args2 = qa02_args(
            Operation.ROUGHNESS_4,
            port=35000,
            probe_report=outside_probe,
            identity_report=outside_identity,
            identity_sha256=sha256_file(outside_identity),
            output=fake_repo / "out.json",
        )
        with pytest.raises(ConfigurationError):
            parse_arguments(args2, repository_root=fake_repo)


def test_hard_link_alias_between_inputs_is_rejected() -> None:
    with external_tempdir() as directory:
        probe = write_probe(directory, 35000)
        alias = directory / "identity-alias.json"
        os.link(probe, alias)
        args = qa02_args(
            Operation.ROUGHNESS_4,
            port=35000,
            probe_report=probe,
            identity_report=alias,
            identity_sha256=sha256_file(alias),
            output=directory / "out.json",
        )
        with pytest.raises(ConfigurationError):
            parse_arguments(args)


def test_missing_directory_input_and_symlink_leaf_are_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with external_tempdir() as directory:
        _probe, identity, digest, output = _files(directory)
        args = qa02_args(
            Operation.ROUGHNESS_4,
            port=35000,
            probe_report=directory / "missing.json",
            identity_report=identity,
            identity_sha256=digest,
            output=output,
        )
        with pytest.raises(ConfigurationError):
            parse_arguments(args)
        new_probe = directory / "not-file"
        new_probe.mkdir()
        args[args.index("--probe-report") + 1] = str(new_probe)
        with pytest.raises(ConfigurationError):
            parse_arguments(args)
        link = directory / "link.json"
        real_lstat = os.lstat

        def fake_lstat(
            path: os.PathLike[str] | str, *a: Any, **kw: Any
        ) -> os.stat_result:
            if Path(path) == link:
                return os.stat_result((stat.S_IFLNK | 0o777, 0, 0, 1, 0, 0, 0, 0, 0, 0))
            return real_lstat(path, *a, **kw)

        monkeypatch.setattr(os, "lstat", fake_lstat)
        args[args.index("--probe-report") + 1] = str(link)
        with pytest.raises(ConfigurationError):
            parse_arguments(args)


def test_reference_requires_p70_bit_for_roughness_four() -> None:
    with external_tempdir() as directory:
        probe = write_probe(directory, 35000)
        report = identity_report_dict(
            identity=make_identity(caps=capabilities(p70=False))
        )
        identity = write_identity(directory, report=report)
        args = qa02_args(
            Operation.ROUGHNESS_4,
            port=35000,
            probe_report=probe,
            identity_report=identity,
            identity_sha256=sha256_file(identity),
            output=directory / "out.json",
        )
        with pytest.raises(ConfigurationError):
            parse_arguments(args)


def test_output_junction_parent_is_rejected() -> None:
    if os.name != "nt":
        pytest.fail("This project targets local Windows NTFS paths")
    with external_tempdir() as directory:
        probe, identity, digest, _output = _files(directory)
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
        args = qa02_args(
            Operation.ROUGHNESS_4,
            port=35000,
            probe_report=probe,
            identity_report=identity,
            identity_sha256=digest,
            output=junction / "out.json",
        )
        with pytest.raises(ConfigurationError):
            parse_arguments(args)
