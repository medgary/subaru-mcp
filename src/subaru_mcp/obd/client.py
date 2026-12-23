"""Read-only Mode 01 client."""

import re
from dataclasses import dataclass

from subaru_mcp.elm.driver import ElmCommandRejected, ElmDriver, ElmProtocolError
from subaru_mcp.obd.pids import PID_LENGTHS, decode_pid, supported_pids


@dataclass(frozen=True)
class ObdReading:
    pid: int
    value: float
    raw: tuple[str, ...]


class ObdClient:
    def __init__(self, driver: ElmDriver) -> None:
        self.driver = driver

    async def read(self, pid: int) -> ObdReading:
        """Read one scalar PID without merging responses from different ECUs."""
        if type(pid) is not int or pid == 0 or pid not in PID_LENGTHS:
            raise ElmCommandRejected("Unsupported scalar PID")
        data, raw = await self._request(pid)
        return ObdReading(pid, decode_pid(pid, data), raw)

    async def discover(self) -> frozenset[int]:
        """Read the first supported-PID bitmap from a single responder."""
        data, _ = await self._request(0)
        return supported_pids(data)

    async def _request(self, pid: int) -> tuple[bytes, tuple[str, ...]]:
        raw = await self.driver.obd_command(f"01{pid:02X}")
        if len(raw) != 1:
            raise ElmProtocolError("Expected exactly one ECU response")
        line = raw[0]
        if not re.fullmatch(r"[0-9A-Fa-f]{2}(?:[ \t]*[0-9A-Fa-f]{2})*", line):
            raise ElmProtocolError("Invalid hexadecimal response")
        payload = bytes.fromhex(line)
        if len(payload) != PID_LENGTHS[pid] + 2 or payload[:2] != bytes((0x41, pid)):
            raise ElmProtocolError("Unexpected response PID, mode or length")
        return payload[2:], raw
