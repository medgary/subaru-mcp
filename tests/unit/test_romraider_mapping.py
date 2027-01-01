from dataclasses import replace

import pytest

from subaru_mcp.registry.mapping import (
    RomRaiderMappingError,
    convert_u8,
    map_romraider,
)
from subaru_mcp.registry.model import (
    Capability,
    ParameterDefinition,
    Priority,
    Protocol,
)
from subaru_mcp.registry.romraider import (
    RomRaiderAddress,
    RomRaiderConversion,
    RomRaiderParameter,
)


def parameter(pid="P70", unit="misfire count", expression="x", address=0xD9):
    return RomRaiderParameter(
        pid,
        "Example",
        "Description",
        (RomRaiderAddress(address, 1, None),),
        Capability(55, 4),
        (RomRaiderConversion(unit, expression, None, None, False),),
        "1",
        "synthetic.xml",
        "a" * 64,
    )


@pytest.mark.parametrize(
    "conversion",
    ["identity", "percent_u8", "temperature_offset_40", "signed_percent_u8"],
)
def test_all_byte_values(conversion):
    for raw in range(256):
        expected = {
            "identity": raw,
            "percent_u8": raw * 100 / 255,
            "temperature_offset_40": raw - 40,
            "signed_percent_u8": (raw - 128) * 100 / 128,
        }[conversion]
        assert convert_u8(conversion, raw) == pytest.approx(expected)


@pytest.mark.parametrize("raw", [-1, 256, True, False, 1.0, "1", None])
def test_invalid_raw(raw):
    with pytest.raises(ValueError):
        convert_u8("identity", raw)


def test_unknown_conversion():
    with pytest.raises(ValueError):
        convert_u8("unknown", 1)


@pytest.mark.parametrize(
    ("pid", "unit", "expression", "address", "conversion", "priority", "hz"),
    [
        ("P70", "misfire count", "x", 0xD9, "identity", Priority.CRITICAL, 10),
        ("P63", "misfire count", "x", 0xCE, "identity", Priority.HIGH, 5),
        ("P64", "misfire count", "x", 0xCF, "identity", Priority.HIGH, 5),
        ("P69", "misfire count", "x", 0xD8, "identity", Priority.HIGH, 5),
        ("P1", "%", "x*100/255", 7, "percent_u8", Priority.HIGH, 5),
        ("P2", "C", "x-40", 8, "temperature_offset_40", Priority.LOW, 1),
        ("P3", "%", "(x-128)*100/128", 9, "signed_percent_u8", Priority.NORMAL, 2),
        ("P4", "%", "(x-128)*100/128", 10, "signed_percent_u8", Priority.NORMAL, 2),
    ],
)
def test_catalog(pid, unit, expression, address, conversion, priority, hz):
    p = parameter(pid, unit, expression, address)
    result = map_romraider([p], selections=[(pid, unit)]).get(pid.lower())
    assert (result.protocol, result.address, result.byte_length) == (
        Protocol.SSM,
        address,
        1,
    )
    assert (result.unit, result.conversion, result.priority, result.target_hz) == (
        unit,
        conversion,
        priority,
        hz,
    )
    assert (result.name, result.description, result.capability) == (
        p.name,
        p.description,
        p.capability,
    )
    assert all(value in result.source for value in (p.source, p.sha256, pid))


@pytest.mark.parametrize(
    "conversion", ["percent_u8", "temperature_offset_40", "signed_percent_u8"]
)
def test_registry_accepts_new_conversion(conversion):
    definition = ParameterDefinition(
        "p1",
        "Example",
        "",
        Protocol.SSM,
        7,
        1,
        "%",
        conversion,
        Capability(55, 4),
        Priority.HIGH,
        5,
        "synthetic",
    )
    assert definition.conversion == conversion


@pytest.mark.parametrize(
    "changes",
    [
        {"target": "2"},
        {"addresses": (RomRaiderAddress(0xD9, 2, None),)},
        {"addresses": (RomRaiderAddress(0xD9, 1, 0),)},
        {"addresses": ()},
        {"addresses": (RomRaiderAddress(0xD9, 1, None),) * 2},
        {
            "conversions": (
                RomRaiderConversion("misfire count", "x+1", None, None, False),
            )
        },
        {
            "conversions": (
                RomRaiderConversion("misfire count", "x", "int8", None, False),
            )
        },
        {
            "conversions": (
                RomRaiderConversion("misfire count", "x", None, "unknown", False),
            )
        },
        {"conversions": (RomRaiderConversion("misfire count", "x", None, None, True),)},
        {"capability": Capability(7, 4)},
    ],
)
def test_reject_metadata(changes):
    with pytest.raises(RomRaiderMappingError):
        map_romraider(
            [replace(parameter(), **changes)], selections=[("P70", "misfire count")]
        )


def test_a_parameter_the_engine_module_also_has_is_readable():
    """`target="3"` means the engine module reports it too, so it can be read."""
    registry = map_romraider(
        [replace(parameter(), target="3")], selections=[("P70", "misfire count")]
    )
    assert tuple(p.id for p in registry.definitions()) == ("p70",)


def test_a_transmission_parameter_is_refused_and_the_module_named():
    """`P148`-style records belong to the TCU: nothing on the engine bus answers them."""
    with pytest.raises(RomRaiderMappingError, match="tcu"):
        map_romraider(
            [replace(parameter(), target="2")], selections=[("P70", "misfire count")]
        )


def test_historical_target_and_selection_order():
    first = replace(parameter(), target=None)
    second = parameter("P63", address=0xCE)
    registry = map_romraider(
        [first, second], selections=[("P63", "misfire count"), ("P70", "misfire count")]
    )
    assert tuple(p.id for p in registry.definitions()) == ("p63", "p70")


@pytest.mark.parametrize(
    "selections",
    [[("P70", "C")], [("P99", "misfire count")], [("P70", "misfire count")] * 2],
)
def test_invalid_selection(selections):
    with pytest.raises(ValueError):
        map_romraider([parameter()], selections=selections)


def test_ambiguous_unit():
    p = parameter()
    with pytest.raises(RomRaiderMappingError):
        map_romraider(
            [replace(p, conversions=p.conversions * 2)],
            selections=[("P70", "misfire count")],
        )


def test_explicit_celsius():
    p = parameter("P2", "C", "x-40", 8)
    p = replace(
        p,
        conversions=(
            *p.conversions,
            RomRaiderConversion("F", "32+9*(x-40)/5", None, None, False),
        ),
    )
    assert map_romraider([p], selections=[("P2", "C")]).get("p2").unit == "C"
