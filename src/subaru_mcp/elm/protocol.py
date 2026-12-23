"""Explicit, read-only OBD-II protocol detection."""

import re

from subaru_mcp.elm.driver import ElmDriver, ElmProtocolError


async def detect_protocol(driver: ElmDriver) -> dict[str, str | bool]:
    """Detect the active OBD-II protocol on an initialized adapter."""
    if await driver.protocol_command("ATSP0") != ("OK",):
        raise ElmProtocolError("Automatic protocol selection not acknowledged")
    replies = await driver.protocol_command("0100")
    if not all(
        re.fullmatch(r"4100[0-9A-Fa-f]{8}", line.replace(" ", "")) for line in replies
    ):
        raise ElmProtocolError("Invalid supported-PID response")
    names = await driver.protocol_command("ATDP")
    if len(names) != 1 or names[0] == "OK":
        raise ElmProtocolError("Invalid protocol name")
    codes = await driver.protocol_command("ATDPN")
    if len(codes) != 1 or not re.fullmatch(r"A?[1-9A-C]", codes[0]):
        raise ElmProtocolError("Invalid protocol code")
    raw = codes[0]
    code = raw[-1]
    family = "K-Line" if code in "345" else "CAN" if code in "6789" else "Other"
    return {
        "name": names[0],
        "code": code,
        "automatic": len(raw) == 2,
        "family": family,
    }
