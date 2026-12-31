"""A value wider than a byte is two addresses and one assembled number."""

import pytest

from subaru_mcp.registry.model import (
    Capability,
    ParameterDefinition,
    Priority,
    Protocol,
)
from subaru_mcp.ssm.values import (
    GroupValueError,
    assemble,
    expand_addresses,
)


def _definition(
    name: str, address: int, width: int, bit: int = 0
) -> ParameterDefinition:
    return ParameterDefinition(
        id=name,
        name=name.upper(),
        description="synthetic",
        protocol=Protocol.SSM,
        address=address,
        byte_length=width,
        unit="count",
        conversion="identity",
        capability=Capability(8, bit),
        priority=Priority.NORMAL,
        target_hz=1.0,
        source="synthetic",
    )


def test_two_one_byte_parameters_take_two_addresses() -> None:
    first = _definition("a", 0x07, 1)
    second = _definition("b", 0x08, 1)
    assert expand_addresses((first, second)) == (0x07, 0x08)


def test_one_two_byte_parameter_takes_two_addresses() -> None:
    assert expand_addresses((_definition("wide", 0x10, 2),)) == (0x10, 0x11)


def test_two_two_byte_parameters_take_four_addresses() -> None:
    wide = _definition("wide", 0x10, 2)
    other = _definition("other", 0x20, 2)
    assert expand_addresses((wide, other)) == (0x10, 0x11, 0x20, 0x21)


def test_a_group_of_one_address_is_not_a_group() -> None:
    with pytest.raises(GroupValueError):
        expand_addresses((_definition("a", 0x07, 1),))


def test_five_addresses_are_out_of_range() -> None:
    definitions = tuple(_definition(f"p{index}", 0x10 + index, 1) for index in range(5))
    with pytest.raises(GroupValueError):
        expand_addresses(definitions)


def test_overlapping_parameters_are_refused() -> None:
    wide = _definition("wide", 0x10, 2)
    conflict = _definition("conflict", 0x11, 1)
    with pytest.raises(GroupValueError):
        expand_addresses((wide, conflict))


def test_three_byte_parameters_are_out_of_scope() -> None:
    with pytest.raises(GroupValueError):
        expand_addresses((_definition("wide", 0x10, 3), _definition("b", 0x20, 1)))


def test_assembly_is_most_significant_first() -> None:
    wide = _definition("wide", 0x10, 2)
    values = assemble((wide,), (0x10, 0x11), b"\x12\x34")
    assert len(values) == 1
    assert values[0].value == 0x1234
    assert values[0].byte_length == 2
    assert values[0].quality == "good"
    assert values[0].as_dict()["address"] == "0x000010"


def test_one_byte_values_keep_their_order() -> None:
    first = _definition("a", 0x07, 1)
    second = _definition("b", 0x08, 1)
    values = assemble((first, second), (0x07, 0x08), b"\x00\x30")
    assert [item.value for item in values] == [0x00, 0x30]
    assert [item.parameter_id for item in values] == ["a", "b"]


def test_two_wide_values_in_one_answer() -> None:
    wide = _definition("wide", 0x10, 2)
    other = _definition("other", 0x20, 2)
    values = assemble((wide, other), (0x10, 0x11, 0x20, 0x21), b"\x12\x34\xab\xcd")
    assert [item.value for item in values] == [0x1234, 0xABCD]


def test_a_parameter_outside_the_exchange_is_refused() -> None:
    wide = _definition("wide", 0x10, 2)
    with pytest.raises(GroupValueError):
        assemble((wide,), (0x20, 0x21), b"\x12\x34")


def test_bytes_out_of_order_are_refused() -> None:
    wide = _definition("wide", 0x10, 2)
    with pytest.raises(GroupValueError):
        assemble((wide,), (0x11, 0x10), b"\x34\x12")


def test_answer_of_the_wrong_length_is_refused() -> None:
    wide = _definition("wide", 0x10, 2)
    with pytest.raises(GroupValueError):
        assemble((wide,), (0x10, 0x11), b"\x12")
