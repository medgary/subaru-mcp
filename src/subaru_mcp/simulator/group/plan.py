"""Plan one snapshot against an immutable synthetic directory."""

import json
from dataclasses import asdict
from hashlib import sha256
from types import MappingProxyType

from .model import Denied, Grant, GroupCapability, GroupReadPlan

CANDIDATES = ("P48", "P49", "P50", "P51")
FIELDS = MappingProxyType(
    {
        "A": (1, 2),
        "B": (4, 5),
        "K": (14, 15),
        "Z": (3,),
        **{k: (i,) for i, k in enumerate("CDEFGHIJ", 6)},
        **{key: (pos,) for pos, key in enumerate(CANDIDATES, 16)},
        "alias": (6,),
    }
)
BLOCKED = MappingProxyType(
    {
        "ambiguous": "ambiguous",
        "rom": "informational",
        "P52": "conflict",
        "P53": "conflict",
        "obd": "protocol",
    }
)


def validate(grant: Grant) -> None:
    if type(grant) is not Grant or type(grant.capability) is not GroupCapability:
        raise Denied("invalid context")
    if (
        any(
            type(s) is not str or not s
            for s in (grant.session, grant.owner, grant.identity, grant.catalog_version)
        )
        or grant.identity != "virtual"
        or grant.catalog_version != "v1"
    ):
        raise Denied("identity")
    for keys in (grant.allowed, grant.conditional, grant.unsupported):
        if type(keys) is not tuple or any(type(k) is not str for k in keys):
            raise Denied("scope")
    if (
        grant.stopped is not False
        or grant.revoked is not False
        or grant.queue_free is not True
    ):
        raise Denied("inactive")
    c = grant.capability
    if any(type(x) is not bool for x in (c.single_shot, c.multi_tx, c.multi_rx)):
        raise Denied("invalid capability")
    if any(
        type(n) is not int or n < 1
        for n in (
            grant.generation,
            grant.grant_revision,
            grant.profile_revision,
            grant.remaining,
            grant.deadline_ms,
            grant.io_ms,
            c.max_read_addresses,
        )
    ):
        raise Denied("range")
    if (
        grant.profile_revision > 33
        or grant.deadline_ms > 60000
        or grant.io_ms > 5000
        or grant.remaining > 240
    ):
        raise Denied("limit")
    if type(grant.hz) not in (int, float) or not 0.1 <= grant.hz <= 1:
        raise Denied("frequency")


def build(ids: tuple[str, ...], grant: Grant) -> GroupReadPlan:
    if (
        type(ids) is not tuple
        or not 1 <= len(ids) <= 8
        or any(type(k) is not str for k in ids)
        or len(set(ids)) != len(ids)
    ):
        raise Denied("invalid selection")
    validate(grant)
    c = grant.capability
    if len(ids) * grant.hz > 2:
        raise Denied("frequency")
    for k in ids:
        if k in BLOCKED:
            raise Denied(BLOCKED[k])
        if k in grant.unsupported or (k in CANDIDATES and k not in grant.conditional):
            raise Denied("capability or conditional scope")
        if k not in FIELDS:
            raise Denied("unknown")
        if k not in grant.allowed:
            raise Denied("not admitted")
    addresses = tuple(a for k in sorted(ids) for a in FIELDS[k])
    n = len(addresses)
    if n < 2:
        raise Denied("single address")
    if n > min(10, c.max_read_addresses):
        raise Denied("size")
    if n > grant.remaining:
        raise Denied("budget")
    if len(set(addresses)) != n:
        raise Denied("overlap")
    if (
        c.single_shot is not True
        or c.multi_tx is not True
        or (n > 6 and c.multi_rx is not True)
    ):
        raise Denied("transport")
    positions = tuple(tuple(addresses.index(a) for a in FIELDS[k]) for k in ids)
    data = json.dumps(
        ("synthetic/v1", ids, addresses, positions, asdict(grant)),
        sort_keys=True,
        separators=(",", ":"),
    )
    return GroupReadPlan(
        ids, grant, addresses, positions, sha256(data.encode()).hexdigest()
    )
