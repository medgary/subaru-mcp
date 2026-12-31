"""Group read rights: a separate authority over named sets of addresses.

A group is not "any permitted addresses together". The existing read policy
answers which addresses may be read one by one; this wrapper answers which
named sets may be read in a single exchange. An empty grant set means the
group path is off, which is the default.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from subaru_mcp.ssm.codec import EcuIdentity
from subaru_mcp.ssm.policy import SsmReadPolicy

MIN_GROUP_ADDRESSES = 2
MAX_GROUP_ADDRESSES = 4


class SsmGroupPolicyError(ValueError):
    """Invalid group grant or malformed group request."""


def validate_group(addresses: Sequence[int]) -> tuple[int, ...]:
    """The one place where a group of addresses is judged acceptable."""
    if not isinstance(addresses, Sequence) or isinstance(
        addresses, (str, bytes, bytearray)
    ):
        raise SsmGroupPolicyError("Expected a sequence of addresses")
    ordered = tuple(addresses)
    if not MIN_GROUP_ADDRESSES <= len(ordered) <= MAX_GROUP_ADDRESSES:
        raise SsmGroupPolicyError(
            f"Expected {MIN_GROUP_ADDRESSES} to {MAX_GROUP_ADDRESSES} addresses"
        )
    if len(set(ordered)) != len(ordered):
        raise SsmGroupPolicyError("Expected distinct addresses")
    for address in ordered:
        if type(address) is not int or not 0 <= address <= 0xFFFFFF:
            raise SsmGroupPolicyError("Expected a 24-bit integer address")
    return ordered


def _whole_spans(grant: tuple[int, ...], spans: list[frozenset[int]]) -> bool:
    """Every span the grant touches is inside the grant as a whole."""
    chosen = frozenset(grant)
    return all((span & chosen) == frozenset() or span <= chosen for span in spans)


@dataclass(frozen=True)
class SsmGroupReadPolicy:
    """Named address sets that may be read in one exchange."""

    read_policy: SsmReadPolicy
    grants: frozenset[tuple[int, ...]] = frozenset()

    def __post_init__(self) -> None:
        if not isinstance(self.read_policy, SsmReadPolicy):
            raise TypeError("Expected a trusted read policy")
        if not isinstance(self.grants, frozenset):
            raise SsmGroupPolicyError("Expected an immutable grant set")
        for grant in self.grants:
            if not isinstance(grant, tuple):
                raise SsmGroupPolicyError("Expected address tuples")
            validate_group(grant)
        if len({frozenset(grant) for grant in self.grants}) != len(self.grants):
            raise SsmGroupPolicyError("Expected grants with distinct address sets")

    @property
    def address_limit(self) -> int:
        return MAX_GROUP_ADDRESSES

    def resolve(self, identity: EcuIdentity) -> frozenset[tuple[int, ...]]:
        """Grants that are a union of whole parameter spans.

        Half of a parameter is never a grant: an address taken from a two-byte
        value drags the other byte with it, otherwise the exchange would carry a
        byte nobody may assemble.
        """
        if not isinstance(identity, EcuIdentity):
            raise TypeError("Expected an ECU identity")
        cover = self.read_policy.resolve_group_cover(identity)
        spans = [
            frozenset(item.address + offset for offset in range(item.byte_length))
            for item in cover
        ]
        permitted = frozenset().union(*spans) if spans else frozenset()
        return frozenset(
            grant
            for grant in self.grants
            if set(grant) <= permitted and _whole_spans(grant, spans)
        )

    def permits(self, identity: EcuIdentity, addresses: Sequence[int]) -> bool:
        try:
            ordered = validate_group(addresses)
        except SsmGroupPolicyError:
            return False
        return ordered in self.resolve(identity)
