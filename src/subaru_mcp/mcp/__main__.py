"""Local launch configuration. No endpoint or permissions come from MCP."""

import argparse
import asyncio
import logging
import sys
from pathlib import Path
from typing import Never

from subaru_mcp.recording import RecordingService, SimulatorProfile
from subaru_mcp.registry.model import (
    Capability,
    ParameterDefinition,
    ParameterRegistry,
    Priority,
    Protocol,
)
from subaru_mcp.replay import ReplaySession


def simulator(mode: str) -> SimulatorProfile:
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
    return SimulatorProfile(
        "local",
        protocol,
        "3" if mode == "ssm-kline" else "6",
        ParameterRegistry(parameters),
        tuple(p.id for p in parameters),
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
    args = parser.parse_args()
    if args.simulator:
        if args.session is not None or args.allow_incomplete or not args.allow:
            parser.error("simulator")
        rights = frozenset(str(args.allow).split(","))
        async with RecordingService(
            args.archive, profile=simulator(args.simulator), permissions=rights
        ) as recorder:
            await serve(
                Application(
                    recorder, rights, diagnostic_metadata=args.diagnostic_metadata
                ),
                sys.stdin.buffer,
                sys.stdout.buffer,
            )
    else:
        if args.diagnostic_metadata:
            parser.error("diagnostic-metadata requires simulator")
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
