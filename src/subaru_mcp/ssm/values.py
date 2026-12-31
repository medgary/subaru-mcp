"""Values assembled from the bytes of one group exchange.

The transport contract stays as it is: one byte per address, in request order.
A parameter wider than one byte occupies as many consecutive addresses as it has
bytes, most significant first; the addresses of a parameter have to appear next
to each other and in ascending order, otherwise the value is refused rather than
guessed.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from subaru_mcp.registry.model import ParameterDefinition
from subaru_mcp.ssm.group import SsmGroupPolicyError, validate_group

SUPPORTED_WIDTHS = (1, 2)
MAX_ADDRESS = 0xFFFFFF


class GroupValueError(ValueError):
    """A value cannot be placed in, or built from, the group exchange."""


@dataclass(frozen=True)
class GroupValue:
    """One parameter as it came out of the group exchange."""

    parameter_id: str
    address: int
    byte_length: int
    value: int
    quality: str

    def as_dict(self) -> dict[str, object]:
        return {
            "id": self.parameter_id,
            "address": f"0x{self.address:06X}",
            "byte_length": self.byte_length,
            "value": self.value,
            "quality": self.quality,
        }


def _span(definition: ParameterDefinition) -> tuple[int, ...]:
    width = definition.byte_length
    if width not in SUPPORTED_WIDTHS:
        raise GroupValueError(f"Unsupported value width: {width}")
    last = definition.address + width - 1
    if definition.address < 0 or last > MAX_ADDRESS:
        raise GroupValueError("Value runs past the last address")
    return tuple(range(definition.address, definition.address + width))


def expand_addresses(definitions: Sequence[ParameterDefinition]) -> tuple[int, ...]:
    """Every byte the group has to ask for, in the order the parameters came in."""
    addresses: list[int] = []
    for definition in definitions:
        if not isinstance(definition, ParameterDefinition):
            raise GroupValueError("Expected parameter definitions")
        addresses.extend(_span(definition))
    if len(set(addresses)) != len(addresses):
        raise GroupValueError("Parameters overlap in the same exchange")
    try:
        return validate_group(addresses)
    except SsmGroupPolicyError as error:
        raise GroupValueError(str(error)) from None


def assemble(
    definitions: Sequence[ParameterDefinition],
    addresses: Sequence[int],
    payload: bytes,
) -> tuple[GroupValue, ...]:
    """Build the values of one answer; a misaligned layout is a refusal."""
    if not isinstance(payload, bytes):
        raise GroupValueError("Expected raw answer bytes")
    if len(payload) != len(addresses):
        raise GroupValueError("Answer length does not match the request")
    values: list[GroupValue] = []
    for definition in definitions:
        span = _span(definition)
        try:
            start = addresses.index(span[0])
        except ValueError:
            raise GroupValueError("Parameter is not part of the exchange") from None
        window = tuple(addresses[start : start + len(span)])
        if window != span:
            raise GroupValueError("Parameter bytes are not contiguous and ascending")
        chunk = payload[start : start + len(span)]
        values.append(
            GroupValue(
                parameter_id=definition.id,
                address=definition.address,
                byte_length=len(span),
                value=int.from_bytes(chunk, "big"),
                quality="good",
            )
        )
    return tuple(values)
