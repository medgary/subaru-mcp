"""Read-only hardware probe CLI (ECU detection is opt-in)."""

import argparse
import asyncio
import json
import math
import os
import sys
import tempfile
from pathlib import Path
from time import perf_counter
from typing import Any

from subaru_mcp.elm.driver import ElmDriver, ElmError, ElmProtocolError
from subaru_mcp.elm.protocol import detect_protocol as detect_ecu_protocol
from subaru_mcp.exceptions import TransportError
from subaru_mcp.transport.base import Transport
from subaru_mcp.transport.tcp import TcpTransport


async def probe(
    transport: Transport,
    *,
    timeout: float = 2.0,
    detect_protocol: bool = False,
    protocol_timeout: float = 30.0,
) -> dict[str, Any]:
    steps: list[dict[str, Any]] = []
    result: dict[str, Any] = {
        "status": "error",
        "adapter": None,
        "ecu_protocol": None,
        "steps": steps,
    }
    phase = "connect"
    try:
        if not math.isfinite(protocol_timeout) or protocol_timeout <= 0:
            raise ValueError("protocol_timeout must be finite and positive")
        driver = ElmDriver(transport, timeout=timeout)
        await transport.connect()
        for command in ("ATI", "ATE0", "ATL0", "ATS0"):
            phase = command
            started = perf_counter()
            response = await driver.command(command)
            steps.append(
                {
                    "command": command,
                    "response": list(response),
                    "elapsed_ms": (perf_counter() - started) * 1000,
                }
            )
            if command == "ATI":
                result["adapter"] = "\n".join(response)
            elif response != ("OK",):
                raise ElmProtocolError("Expected OK")
        if detect_protocol:
            phase = "detect_protocol"
            # Exclusive ownership: extend TCP deadlines only for this phase.
            if isinstance(transport, TcpTransport):
                transport.timeout = protocol_timeout
            driver.timeout = protocol_timeout
            async with asyncio.timeout(protocol_timeout):
                result["ecu_protocol"] = await detect_ecu_protocol(driver)
        result["status"] = "ok"
    except (TransportError, ElmError, OSError, ValueError, TimeoutError) as exc:
        result["error"] = f"{phase}: {type(exc).__name__}: {exc}"
    finally:
        try:
            await transport.close()
        except (TransportError, OSError) as exc:
            result["status"] = "error"
            previous = result.get("error")
            detail = f"close: {type(exc).__name__}: {exc}"
            result["error"] = f"{previous}; {detail}" if previous else detail
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("--timeout", type=float, default=2.0)
    parser.add_argument("--detect-protocol", action="store_true")
    parser.add_argument("--protocol-timeout", type=float, default=30.0)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if not args.host or any(c.isspace() or ord(c) < 32 for c in args.host):
        parser.error("--host must be a nonempty hostname or IP without whitespace")
    if not 1 <= args.port <= 65535:
        parser.error("--port must be in 1..65535")
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout must be finite and positive")
    if not math.isfinite(args.protocol_timeout) or args.protocol_timeout <= 0:
        parser.error("--protocol-timeout must be finite and positive")
    try:
        if args.output.exists() or args.output.is_symlink():
            raise FileExistsError(f"Report already exists: {args.output}")
        # Stage in the destination directory; publish without replacing a file.
        with tempfile.TemporaryDirectory(dir=args.output.parent) as directory:
            staged = Path(directory) / "report.json"
            transport = TcpTransport(args.host, args.port, timeout=args.timeout)
            result = asyncio.run(
                probe(
                    transport,
                    timeout=args.timeout,
                    detect_protocol=args.detect_protocol,
                    protocol_timeout=args.protocol_timeout,
                )
            )
            result["host"] = args.host
            result["port"] = args.port
            with staged.open("x", encoding="utf-8") as report:
                json.dump(result, report, ensure_ascii=False, allow_nan=False, indent=2)
                report.write("\n")
                report.flush()
                os.fsync(report.fileno())
            os.link(staged, args.output)
    except (OSError, ValueError) as exc:
        print(f"Probe failed: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Probe interrupted", file=sys.stderr)
        return 1
    return 0 if result["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
