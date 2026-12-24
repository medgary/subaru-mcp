"""Deterministic subset of ELM327 used by the diagnostic stack."""

import re
from collections.abc import Mapping

from subaru_mcp.obd.pids import PID_LENGTHS
from subaru_mcp.simulator.ecu import VirtualEcu, VirtualEcuError

_CONFIG = {
    "6": ("ATSP6", "ATCAF1", "ATH0", "ATSH7E0", "ATCRA7E8"),
    "3": ("ATSP3", "ATIB48", "ATH1", "ATBI", "ATSH8010F0"),
}


class VirtualElm:
    def __init__(
        self,
        ecu: VirtualEcu,
        *,
        protocol: str = "6",
        obd: Mapping[int, bytes] | None = None,
    ) -> None:
        if protocol not in _CONFIG:
            raise ValueError("Unsupported protocol")
        self._ecu = ecu
        self._protocol = protocol
        self._obd: dict[int, bytes] = {}
        self.set_obd_payloads(obd if obd is not None else {})
        self._echo = True
        self._spaces = True
        self._linefeeds = False
        self._automatic = True
        self._configured = 0

    def set_obd_payloads(self, obd: Mapping[int, bytes]) -> None:
        """Replace local simulator data without changing adapter settings."""
        updated = dict(obd)
        for pid, payload in updated.items():
            if (
                type(pid) is not int
                or pid == 0
                or pid not in PID_LENGTHS
                or not isinstance(payload, bytes)
                or len(payload) != PID_LENGTHS[pid]
            ):
                raise ValueError("Invalid OBD payload")
        self._obd = updated

    def _hex(self, data: bytes) -> str:
        return (data.hex(" ") if self._spaces else data.hex()).upper()

    def exchange(self, command: str) -> bytes:
        valid = (
            isinstance(command, str) and re.fullmatch(r"[A-Z0-9]+", command) is not None
        )
        echo = [command] if valid and self._echo else []
        lines = self._respond(command) if valid else ["?"]
        separator = "\r\n" if self._linefeeds else "\r"
        return (separator.join(echo + lines) + separator + ">").encode("ascii")

    def _respond(self, command: str) -> list[str]:
        if command == "ATI":
            return ["ELM327 v1.5"]
        if command in ("ATE0", "ATE1", "ATL0", "ATL1", "ATS0", "ATS1"):
            enabled = command.endswith("1")
            if command.startswith("ATE"):
                self._echo = enabled
            elif command.startswith("ATL"):
                self._linefeeds = enabled
            else:
                self._spaces = enabled
            return ["OK"]
        if command == "ATSP0":
            self._automatic = True
            self._configured = 0
            return ["OK"]
        if command == "ATDP":
            return [
                "ISO 15765-4 (CAN 11/500)" if self._protocol == "6" else "ISO 9141-2"
            ]
        if command == "ATDPN":
            return [("A" if self._automatic else "") + self._protocol]
        config = _CONFIG[self._protocol]
        if command == config[0]:
            self._automatic = False
            self._configured = 1
            return ["OK"]
        if self._configured < len(config) and command == config[self._configured]:
            self._configured += 1
            return ["OK"]
        if command in ("0100", "0120"):
            base = 0 if command == "0100" else 0x20
            mask = sum(
                1 << (base + 32 - pid) for pid in self._obd if base < pid <= base + 32
            )
            if base == 0 and any(0x20 < pid <= 0x40 for pid in self._obd):
                mask |= 1
            if base == 0x20 and not mask:
                return ["NO DATA"]
            return [self._hex(bytes((0x41, base)) + mask.to_bytes(4, "big"))]
        if re.fullmatch(r"01[0-9A-F]{2}", command) and command != "01BF":
            pid = int(command[2:], 16)  # noqa: FURB166
            payload = self._obd.get(pid)
            return [
                "NO DATA"
                if payload is None
                else self._hex(bytes((0x41, pid)) + payload)
            ]
        if self._configured != len(config) or not re.fullmatch(
            r"(?:[0-9A-F]{2})+", command
        ):
            return ["?"]
        body = bytes.fromhex(command)
        is_can = self._protocol == "6"
        if not is_can:
            if body[0] != len(body) - 1:
                return ["?"]
            body = body[1:]
        try:
            response = self._ecu.handle_request(body, is_can=is_can)
        except VirtualEcuError as error:
            return ["NO DATA" if str(error) == "Unknown address" else "?"]
        if not is_can:
            frame = bytes((0x80, 0xF0, 0x10, len(response))) + response
            return [self._hex(frame + bytes((sum(frame) % 256,)))]
        if len(response) <= 7:
            return [self._hex(response)]
        chunks = [response[:6]] + [
            response[i : i + 7] for i in range(6, len(response), 7)
        ]
        return [f"{len(response):03X}"] + [
            f"{i % 16:X}: {self._hex(chunk)}" for i, chunk in enumerate(chunks)
        ]
