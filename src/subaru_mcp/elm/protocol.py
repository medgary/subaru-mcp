"""Explicit, read-only OBD-II protocol detection."""

import re

from subaru_mcp.elm.driver import ElmDriver, ElmProtocolError


def parse_protocol_name(replies: tuple[str, ...]) -> str:
    if len(replies) != 1 or replies[0] == "OK":
        raise ElmProtocolError("Invalid protocol name")
    return replies[0]


def parse_protocol_code(name: str, replies: tuple[str, ...]) -> dict[str, str | bool]:
    if len(replies) != 1 or not re.fullmatch(r"A?[1-9A-C]", replies[0]):
        raise ElmProtocolError("Invalid protocol code")
    raw = replies[0]
    code = raw[-1]
    family = "K-Line" if code in "345" else "CAN" if code in "6789" else "Other"
    return {
        "name": name,
        "code": code,
        "automatic": len(raw) == 2,
        "family": family,
    }


async def detect_protocol(driver: ElmDriver) -> dict[str, str | bool]:
    """Detect the active OBD-II protocol on an initialized adapter."""
    if await driver.protocol_command("ATSP0") != ("OK",):
        raise ElmProtocolError("Automatic protocol selection not acknowledged")
    replies = await driver.protocol_command("0100")
    if not all(
        re.fullmatch(r"4100[0-9A-Fa-f]{8}", line.replace(" ", "")) for line in replies
    ):
        raise ElmProtocolError("Invalid supported-PID response")
    name = parse_protocol_name(await driver.protocol_command("ATDP"))
    return parse_protocol_code(name, await driver.protocol_command("ATDPN"))
