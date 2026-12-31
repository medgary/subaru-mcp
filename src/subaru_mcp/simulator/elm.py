"""Deterministic subset of ELM327 used by the diagnostic stack."""

import re
from collections.abc import Mapping

from subaru_mcp.obd.pids import PID_LENGTHS
from subaru_mcp.simulator.ecu import VirtualEcu, VirtualEcuError

_CONFIG = {
    "6": ("ATSP6", "ATCAF1", "ATH0", "ATSH7E0", "ATCRA7E8"),
    "3": ("ATSP3", "ATIB48", "ATH1", "ATBI", "ATSH8010F0"),
}

_FLOW_CONTROL = "30 00 00 00 00 00 00 00"
_FLOW_CONTROL_WAIT = "31 00 00 00 00 00 00 00"
_FLOW_CONTROL_OVERFLOW = "32 00 00 00 00 00 00 00"

# Refusals seen on the reference car or wanted by a scenario.
GROUP_FAULTS = frozenset(
    {"flow_wait", "flow_overflow", "no_data_last", "reject_last", "no_data_between"}
)


class VirtualElm:
    def __init__(
        self,
        ecu: VirtualEcu,
        *,
        protocol: str = "6",
        obd: Mapping[int, bytes] | None = None,
        group_fault: str | None = None,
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
        self._caf = 1
        self._frame_body = bytearray()
        self._frame_total: int | None = None
        self.set_group_fault(group_fault)

    def set_group_fault(self, fault: str | None) -> None:
        """Choose how the simulated adapter behaves during a manual transfer."""
        if fault is not None and fault not in GROUP_FAULTS:
            raise ValueError("Invalid group fault")
        self._group_fault = fault
        self._frame_body = bytearray()
        self._frame_total = None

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
        # An ELM327 ignores spaces anywhere in a command, so does the simulator.
        compact = command.replace(" ", "") if isinstance(command, str) else ""
        valid = re.fullmatch(r"[A-Z0-9]+", compact) is not None
        echo = [command] if valid and self._echo else []
        lines = self._respond(compact) if valid else ["?"]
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
        if command in config:
            # A real adapter accepts its configuration commands again at any
            # time; the manual group path re-sends the header and the filter.
            return ["OK"]
        if command in ("ATCAF0", "ATCAF1"):
            self._caf = 1 if command == "ATCAF1" else 0
            self._frame_body = bytearray()
            self._frame_total = None
            return ["OK"]
        if re.fullmatch(r"ATST[0-9A-F]{2}", command) is not None:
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
        if self._protocol == "6" and self._caf == 0:
            return self._manual_frames(body)
        if self._protocol == "6" and len(body) > 7:
            # The real adapter cannot send more than seven data bytes in CAF1.
            return ["?"]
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

    def _manual_frames(self, frame: bytes) -> list[str]:
        """One raw ISO-TP frame in ATCAF0, as the adapter transmits it."""
        if len(frame) != 8:
            return ["?"]
        kind = frame[0] >> 4
        if kind == 0x1:
            self._frame_total = ((frame[0] & 0x0F) << 8) | frame[1]
            self._frame_body = bytearray(frame[2:])
            if self._frame_total <= len(self._frame_body):
                return ["?"]
            if self._group_fault == "flow_wait":
                return [_FLOW_CONTROL_WAIT]
            if self._group_fault == "flow_overflow":
                return [_FLOW_CONTROL_OVERFLOW]
            return [_FLOW_CONTROL]
        if kind == 0x2:
            if self._frame_total is None:
                return ["?"]
            self._frame_body.extend(frame[1:])
            if len(self._frame_body) < self._frame_total:
                # A continuation in the middle is answered with nothing: the
                # ECU speaks only when the request is complete.
                return ["NO DATA"] if self._group_fault == "no_data_between" else []
            request = bytes(self._frame_body[: self._frame_total])
            self._frame_body = bytearray()
            self._frame_total = None
            if self._group_fault == "no_data_last":
                return ["NO DATA"]
            if self._group_fault == "reject_last":
                return ["?"]
            try:
                response = self._ecu.handle_request(request, is_can=True)
            except VirtualEcuError as error:
                return ["NO DATA" if str(error) == "Unknown address" else "?"]
            if not 1 <= len(response) <= 7:
                return ["?"]
            return [
                self._hex(bytes([len(response)]) + response + bytes(7 - len(response)))
            ]
        return ["?"]
