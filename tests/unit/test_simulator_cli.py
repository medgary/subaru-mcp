import pytest

from subaru_mcp.simulator.cli import main, parse_args


def test_defaults():
    args = parse_args([])
    assert (args.scenario, args.protocol, args.port) == ("healthy", "6", 35000)
    assert args.fault_profile is None
    assert args.time_scale == 1.0


def test_explicit_options():
    args = parse_args(
        [
            "--scenario",
            "p0304_hot_load",
            "--protocol",
            "3",
            "--port",
            "0",
            "--fault-profile",
            "slow_ecu",
            "--time-scale",
            "0",
        ]
    )
    assert (args.scenario, args.protocol, args.port) == ("p0304_hot_load", "3", 0)
    assert args.fault_profile == "slow_ecu"
    assert args.time_scale == 0


@pytest.mark.parametrize(
    "argv",
    [
        ["--scenario", "unknown"],
        ["--protocol", "7"],
        ["--port", "-1"],
        ["--port", "65536"],
        ["--port", "abc"],
        ["--fault-profile", "unknown"],
        ["--time-scale", "-1"],
        ["--time-scale", "nan"],
        ["--time-scale", "inf"],
        ["--list-scenarios", "--list-fault-profiles"],
    ],
)
def test_invalid_arguments(argv):
    with pytest.raises(SystemExit) as exc:
        parse_args(argv)
    assert exc.value.code == 2


def test_help(capsys):
    with pytest.raises(SystemExit) as exc:
        parse_args(["--help"])
    assert exc.value.code == 0
    assert "--time-scale" in capsys.readouterr().out


def test_list_scenarios(capsys):
    assert main(["--list-scenarios"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "healthy",
        "p0304_hot_load",
        "intermittent_misfire",
        "multiple_cylinder_misfire",
        "unsupported_parameter",
    ]


def test_list_fault_profiles(capsys):
    assert main(["--list-fault-profiles"]) == 0
    assert capsys.readouterr().out.splitlines() == ["unstable_connection", "slow_ecu"]
