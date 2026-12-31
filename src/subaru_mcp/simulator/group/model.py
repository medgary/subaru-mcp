"""Closed synthetic fixtures. No production catalog or transport grants."""

from dataclasses import dataclass


class Denied(ValueError):
    """No new exchange is permitted."""


@dataclass(frozen=True, slots=True)
class GroupCapability:
    max_read_addresses: int = 10
    single_shot: bool = True
    multi_tx: bool = True
    multi_rx: bool = True


@dataclass(frozen=True, slots=True)
class Grant:
    session: str = "simulation"
    identity: str = "virtual"
    owner: str = "owner"
    catalog_version: str = "v1"
    generation: int = 1
    profile_revision: int = 1
    grant_revision: int = 1
    capability: GroupCapability = GroupCapability()
    allowed: tuple[str, ...] = tuple("ABCDEFGHIJKZ") + ("alias", "P48")
    conditional: tuple[str, ...] = ()
    unsupported: tuple[str, ...] = ()
    remaining: int = 240
    hz: float = 0.2
    deadline_ms: int = 60000
    io_ms: int = 5000
    queue_free: bool = True
    stopped: bool = False
    revoked: bool = False


@dataclass(frozen=True, slots=True)
class GroupReadPlan:
    ids: tuple[str, ...]
    grant: Grant
    addresses: tuple[int, ...]
    positions: tuple[tuple[int, ...], ...]
    digest: str


@dataclass(frozen=True, slots=True)
class Value:
    key: str
    value: int | None
    quality: str
    unit: str = "count"


@dataclass(frozen=True, slots=True)
class GroupResult:
    plan: GroupReadPlan
    attempt_id: str
    packet_id: str
    start_ms: int
    end_ms: int
    values: tuple[Value, ...]
    error: str | None
