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
        """Grants whose every address the group cover permits."""
        if not isinstance(identity, EcuIdentity):
            raise TypeError("Expected an ECU identity")
        permitted = {
            item.address + offset
            for item in self.read_policy.resolve_group_cover(identity)
            for offset in range(item.byte_length)
        }
        return frozenset(grant for grant in self.grants if set(grant) <= permitted)

    def permits(self, identity: EcuIdentity, addresses: Sequence[int]) -> bool:
        try:
            ordered = validate_group(addresses)
        except SsmGroupPolicyError:
            return False
        return ordered in self.resolve(identity)
