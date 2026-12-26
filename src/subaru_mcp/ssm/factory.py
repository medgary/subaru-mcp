"""Conservative selection from an already detected OBD-II protocol."""

from collections.abc import Mapping

from subaru_mcp.elm.driver import ElmDriver, ElmProtocolError
from subaru_mcp.ssm.can import SsmCanTransport
from subaru_mcp.ssm.kline import SsmKlineTransport
from subaru_mcp.ssm.policy import SsmReadPolicy
from subaru_mcp.ssm.transport import SsmElmSession, SsmTransport


def create_ssm_transport(
    driver: ElmDriver,
    protocol: Mapping[str, str | bool],
    *,
    policy: SsmReadPolicy | None = None,
) -> SsmTransport:
    """Select a candidate without performing I/O or claiming SSM support."""
    code = protocol.get("code")
    if code not in ("3", "4", "5", "6"):
        raise ElmProtocolError("Unsupported SSM transport protocol")
    family = "CAN" if code == "6" else "K-Line"
    if protocol.get("family", family) != family:
        raise ElmProtocolError("Inconsistent protocol family")
    session = SsmElmSession(driver, policy=policy)
    if code == "6":
        return SsmCanTransport(session)
    return SsmKlineTransport(session)
