from dataclasses import dataclass, field

from subaru_mcp.obd.evidence import ObdCapabilityEvidence
from subaru_mcp.obd.pids import supported_pids
from subaru_mcp.registry.model import ENGINE_TARGETS
from subaru_mcp.registry.ssm_resolver import capability_bit

from .model import Entry


@dataclass(frozen=True, slots=True)
class Session:
    session_id: str
    version: str
    protocol: str
    groups: frozenset[str]
    identity_matches: bool
    fresh: bool
    capabilities: bytes = b""
    masks: ObdCapabilityEvidence = field(default_factory=ObdCapabilityEvidence)
    conditional: frozenset[str] = frozenset()
    revoked: bool = False
    expired: bool = False
    operation_allowed: bool = False

    def __post_init__(self) -> None:
        import re

        if (
            type(self.session_id) is not str
            or type(self.protocol) is not str
            or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}", self.session_id)
            or type(self.version) is not str
            or self.protocol not in ("ssm", "obd")
            or type(self.capabilities) is not bytes
            or type(self.masks) is not ObdCapabilityEvidence
            or any(
                type(x) is not bool
                for x in (
                    self.identity_matches,
                    self.fresh,
                    self.revoked,
                    self.expired,
                    self.operation_allowed,
                )
            )
            or any(
                type(scope) is not frozenset or any(type(v) is not str for v in scope)
                for scope in (self.groups, self.conditional)
            )
        ):
            raise ValueError("invalid_argument")


def support(e: Entry, s: Session) -> str:
    e.require_built()
    if s.protocol != e.protocol or not s.fresh or not s.identity_matches:
        return "unknown"
    if e.protocol == "obd":
        assert e.address is not None
        first = s.masks.first
        if first is None:
            return "unknown"
        if e.address > 32 and not first[3] & 1:
            return "unsupported"
        mask = s.masks.second if e.address > 32 else first
        if mask is None:
            return "unknown"
        present = (e.address - 1) % 32 + 1 in supported_pids(mask)
    else:
        if e.capability is None:
            return "unknown"
        present_bit = capability_bit(e.capability, s.capabilities)
        if present_bit is None:
            return "unknown"
        present = present_bit
    return "supported" if present else "unsupported"


def decode(e: Entry, data: bytes) -> float:
    """Pure conversion test helper. Never authorizes I/O."""
    from subaru_mcp.obd.pids import decode_pid
    from subaru_mcp.registry.mapping import convert_u8

    e.require_built()
    if (
        type(data) is not bytes
        or len(data) != e.width
        or e.ambiguous
        or e.formula not in ("verified", "candidate")
    ):
        raise ValueError("invalid_argument")
    if e.protocol == "obd" and e.address is not None:
        return decode_pid(e.address, data)
    if len(data) != 1:
        raise ValueError("invalid_argument")
    if e.conversion == "angle":
        return float(data[0] - 50)
    return convert_u8(e.conversion, data[0])


def evaluate(e: Entry, s: Session | None, version: str) -> tuple[str, str, list[str]]:
    e.require_built(version)
    reasons = []
    if e.ambiguous:
        reasons.append("definition_ambiguous")
    blocked = (
        e.ambiguous
        or e.formula in ("conflict", "unsupported")
        or e.kind in ("extended", "switch")
        or e.target not in ENGINE_TARGETS
    )
    if e.formula in ("conflict", "unsupported"):
        reasons.append("formula_" + e.formula)
    if s is None:
        return "not_evaluated", "not_evaluated", ["identity_not_evaluated", *reasons]
    state = support(e, s)
    if not s.identity_matches:
        reasons.append("identity_mismatch")
    if state != "supported":
        reasons.append("capability_" + state)
    if s.revoked:
        reasons.append("grant_revoked")
    if s.expired:
        reasons.append("grant_expired")
    if (
        s.version != version
        or s.protocol != e.protocol
        or e.group not in s.groups
        or not s.operation_allowed
    ):
        reasons.append("owner_scope_denied")
    if blocked:
        return state, "blocked", reasons
    if e.formula == "candidate":
        if e.key not in ("p48", "p49", "p50", "p51") or e.key not in s.conditional:
            reasons.append("formula_unverified")
        if not reasons:
            return state, "conditional", ["owner_conditional_candidate"]
    return state, "not_admitted" if reasons else "admitted", reasons
