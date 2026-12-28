"""Local launch configuration. No endpoint or permissions come from MCP."""

import argparse
import asyncio
import logging
import sys
from dataclasses import replace
from pathlib import Path
from typing import Never

from subaru_mcp.mcp._scenario_options import (
    OnceAction,
    normalize_local_argv,
    scenario_name,
    scenario_step,
    trigger_rule,
)
from subaru_mcp.recording import RecordingService, SimulatorProfile
from subaru_mcp.registry.model import (
    Capability,
    ParameterDefinition,
    ParameterRegistry,
    Priority,
    Protocol,
)
from subaru_mcp.replay import ReplaySession
from subaru_mcp.telemetry.capture import ThresholdRule


def simulator(
    mode: str,
    *,
    scenario: str = "healthy",
    scenario_step: int = 0,
    trigger: ThresholdRule | None = None,
) -> SimulatorProfile:
    if mode == "obd-can":
        protocol = Protocol.OBD
        parameters = tuple(
            ParameterDefinition(
                name,
                name,
                "",
                protocol,
                pid,
                length,
                unit,
                "obd_pid",
                None,
                priority,
                hz,
                "simulator",
            )
            for name, pid, length, unit, priority, hz in (
                ("rpm", 12, 2, "rpm", Priority.CRITICAL, 10),
                ("load", 4, 1, "%", Priority.HIGH, 5),
                ("coolant", 5, 1, "C", Priority.LOW, 1),
            )
        )
    else:
        protocol = Protocol.SSM
        parameters = tuple(
            ParameterDefinition(
                f"roughness_{i}",
                f"Cylinder {i}",
                "",
                protocol,
                address,
                1,
                "count",
                "identity",
                Capability(55, 8 - i),
                Priority.CRITICAL if i == 4 else Priority.HIGH,
                10 if i == 4 else 5,
                "simulator",
            )
            for i, address in enumerate((0xCE, 0xCF, 0xD8, 0xD9), 1)
        )
    initial_ids = tuple(p.id for p in parameters)
    if protocol is Protocol.SSM and scenario == "unsupported_parameter":
        initial_ids = initial_ids[:3]
    return SimulatorProfile(
        "local",
        protocol,
        "3" if mode == "ssm-kline" else "6",
        ParameterRegistry(parameters),
        initial_ids,
        rule=trigger,
        scenario=scenario,
        scenario_step=scenario_step,
    )


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        self.exit(2, "Invalid local configuration.\n")


async def main() -> None:
    from subaru_mcp.mcp.application import Application
    from subaru_mcp.mcp.wire import serve

    parser = Parser(allow_abbrev=False)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--session")
    parser.add_argument("--allow-incomplete", action="store_true")
    parser.add_argument("--simulator", choices=["obd-can", "ssm-can", "ssm-kline"])
    parser.add_argument("--allow")
    parser.add_argument(
        "--diagnostic-metadata",
        action="store_true",
        help="Enable extended MCP responses with reason_code and active_tasks.",
    )
    parser.add_argument(
        "--scenario",
        action=OnceAction,
        type=scenario_name,
        metavar="NAME",
        help="Choose one named local simulator scenario.",
    )
    parser.add_argument(
        "--scenario-step",
        action=OnceAction,
        type=scenario_step,
        metavar="N",
        help="Virtual seconds per poll, from 0 to 10; requires --scenario.",
    )
    parser.add_argument(
        "--trigger",
        action=OnceAction,
        nargs=3,
        metavar=("ID", "UNIT", "THRESHOLD"),
        help="One inclusive local trigger rule: ID UNIT THRESHOLD.",
    )
    args = parser.parse_args(normalize_local_argv(sys.argv[1:]))
    if args.simulator:
        if args.session is not None or args.allow_incomplete or not args.allow:
            parser.error("simulator")
        rights = frozenset(str(args.allow).split(","))
        explicit_scenario = args.scenario is not None
        if args.scenario_step is not None and not explicit_scenario:
            parser.error("scenario-step requires scenario")
        scenario = args.scenario if explicit_scenario else "healthy"
        step = (
            args.scenario_step
            if args.scenario_step is not None
            else (1 if explicit_scenario else 0)
        )
        try:
            profile = simulator(args.simulator, scenario=scenario, scenario_step=step)
            if args.trigger is not None:
                profile = replace(
                    profile,
                    rule=trigger_rule(args.trigger, profile.protocol, profile.registry),
                )
        except ValueError:
            parser.error("local scenario configuration")
        async with RecordingService(
            args.archive, profile=profile, permissions=rights
        ) as recorder:
            await serve(
                Application(
                    recorder, rights, diagnostic_metadata=args.diagnostic_metadata
                ),
                sys.stdin.buffer,
                sys.stdout.buffer,
            )
    else:
        if (
            args.diagnostic_metadata
            or args.scenario is not None
            or args.scenario_step is not None
            or args.trigger is not None
        ):
            parser.error("local options require simulator")
        if not args.session or args.allow is not None:
            parser.error("replay")
        with ReplaySession(
            args.archive, args.session, allow_incomplete=args.allow_incomplete
        ) as replay:
            await serve(
                Application(replay, frozenset({"read"})),
                sys.stdin.buffer,
                sys.stdout.buffer,
            )


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    try:
        asyncio.run(main())
    except ImportError:
        sys.exit("Install the mcp extra.")
    except (KeyboardInterrupt, BrokenPipeError):
        sys.exit(0)
    except Exception:  # noqa: BLE001
        sys.exit("MCP service unavailable.")
