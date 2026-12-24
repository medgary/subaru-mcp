"""Command-line entry point for the local diagnostic simulator."""

import argparse
import asyncio
import math
import sys
from collections.abc import Sequence

from subaru_mcp.simulator.diagnostic import DiagnosticScenario, scenario_names
from subaru_mcp.simulator.faults import (
    FaultInjectionEngine,
    fault_profile,
    fault_profile_names,
)
from subaru_mcp.simulator.server import SimulatorServer


def _port(value: str) -> int:
    port = int(value)
    if not 0 <= port <= 65535:
        raise argparse.ArgumentTypeError("port must be between 0 and 65535")
    return port


def _time_scale(value: str) -> float:
    scale = float(value)
    if not math.isfinite(scale) or scale < 0:
        raise argparse.ArgumentTypeError("time scale must be finite and nonnegative")
    return scale


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Local Subaru diagnostic simulator")
    parser.add_argument("--scenario", choices=scenario_names(), default="healthy")
    parser.add_argument("--protocol", choices=("3", "6"), default="6")
    parser.add_argument("--port", type=_port, default=35000)
    parser.add_argument("--fault-profile", choices=fault_profile_names())
    parser.add_argument("--time-scale", type=_time_scale, default=1.0)
    listing = parser.add_mutually_exclusive_group()
    listing.add_argument("--list-scenarios", action="store_true")
    listing.add_argument("--list-fault-profiles", action="store_true")
    return parser.parse_args(argv)


async def _run(args: argparse.Namespace) -> None:
    scenario = DiagnosticScenario(args.scenario, protocol=args.protocol)
    faults = (
        FaultInjectionEngine(fault_profile(args.fault_profile))
        if args.fault_profile is not None
        else None
    )
    server = SimulatorServer(scenario.adapter, port=args.port, faults=faults)
    try:
        await server.start()
        print(f"Listening on 127.0.0.1:{server.port}", flush=True)
        loop = asyncio.get_running_loop()
        previous = loop.time()
        while True:
            await asyncio.sleep(0.1)
            now = loop.time()
            scenario.advance((now - previous) * args.time_scale)
            previous = now
    finally:
        await server.close()


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    if args.list_scenarios or args.list_fault_profiles:
        names = scenario_names() if args.list_scenarios else fault_profile_names()
        for name in names:
            print(name)
        return 0
    try:
        asyncio.run(_run(args))
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError) as exc:
        print(f"Simulator error: {exc}", file=sys.stderr)
        return 1
    return 0
