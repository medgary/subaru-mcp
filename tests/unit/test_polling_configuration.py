from dataclasses import replace

import pytest

from subaru_mcp.registry.capability import CapabilityStatus, ResolvedParameter
from subaru_mcp.registry.model import (
    Capability,
    ParameterDefinition,
    Priority,
    Protocol,
)
from subaru_mcp.registry.resolved_catalog import ResolvedParameterCatalog
from subaru_mcp.scheduler.configuration import PollingOverride, reconfigure_schedule
from subaru_mcp.scheduler.model import build_schedule


def parameter(name, protocol=Protocol.SSM, status=CapabilityStatus.SUPPORTED):
    definition = ParameterDefinition(
        name,
        "Parameter",
        "",
        protocol,
        0xD9 if protocol is Protocol.SSM else 0x0C,
        1 if protocol is Protocol.SSM else 2,
        "count",
        "identity" if protocol is Protocol.SSM else "obd_pid",
        Capability(55, 4) if protocol is Protocol.SSM else None,
        Priority.CRITICAL,
        10,
        "synthetic",
    )
    return ResolvedParameter(definition, status, "synthetic")


def setup():
    catalog = ResolvedParameterCatalog((parameter("a"), parameter("b"), parameter("c")))
    tasks = build_schedule(catalog, protocol=Protocol.SSM, start_ns=7)
    return catalog, tasks


def apply(tasks, catalog, overrides=(), now=450_000_000, protocol=Protocol.SSM):
    return reconfigure_schedule(
        tasks, catalog, overrides, protocol=protocol, now_ns=now
    )


@pytest.mark.parametrize("name", ["", "A", "a-b", " a", None, 1])
def test_invalid_id(name):
    with pytest.raises(ValueError):
        PollingOverride(name)


@pytest.mark.parametrize("hz", [0, -1, True, float("nan"), float("inf"), 1e10, "5"])
def test_invalid_frequency(hz):
    with pytest.raises(ValueError):
        PollingOverride("a", target_hz=hz)


@pytest.mark.parametrize("enabled", [0, 1, "true"])
def test_invalid_enabled(enabled):
    with pytest.raises(ValueError):
        PollingOverride("a", enabled=enabled)


def test_invalid_priority():
    with pytest.raises(ValueError):
        PollingOverride("a", priority="high")


def test_no_change():
    catalog, tasks = setup()
    result = apply(tasks, catalog)
    assert result == tasks
    assert all(a is b for a, b in zip(result, tasks, strict=True))


def test_frequency():
    catalog, tasks = setup()
    result = apply(tasks, catalog, (PollingOverride("a", target_hz=5),))
    assert result[0].interval_ns == 200_000_000
    assert result[0].next_due_ns == 650_000_000
    assert result[0].parameter.definition.target_hz == 5
    assert result[1] is tasks[1]
    assert catalog.get("a").definition.target_hz == 10
    assert tasks[0].next_due_ns == 7


def test_priority():
    catalog, tasks = setup()
    result = apply(tasks, catalog, (PollingOverride("a", priority=Priority.LOW),))
    assert result[0].parameter.definition.priority is Priority.LOW
    assert result[0].next_due_ns == 7
    assert result[0].interval_ns == tasks[0].interval_ns


def test_same_frequency():
    catalog, tasks = setup()
    assert apply(tasks, catalog, (PollingOverride("a", target_hz=10),))[0] is tasks[0]


def test_disable_enable():
    catalog, tasks = setup()
    reduced = apply(tasks, catalog, (PollingOverride("b", enabled=False),))
    assert reduced == (tasks[0], tasks[2])
    result = apply(reduced, catalog, (PollingOverride("b", enabled=True, target_hz=5),))
    assert result[:2] == reduced
    assert result[2].parameter.definition.id == "b"
    assert result[2].next_due_ns == 450_000_000
    assert result[2].interval_ns == 200_000_000


def test_catalog_order():
    catalog, tasks = setup()
    result = apply(
        tasks[:1],
        catalog,
        (PollingOverride("c", enabled=True), PollingOverride("b", enabled=True)),
    )
    assert [t.parameter.definition.id for t in result] == ["a", "b", "c"]


def test_preserve_previous_override():
    catalog, tasks = setup()
    changed = apply(tasks, catalog, (PollingOverride("a", target_hz=5),))
    result = apply(changed, catalog, (PollingOverride("a", priority=Priority.LOW),))
    assert result[0].interval_ns == changed[0].interval_ns
    assert result[0].next_due_ns == changed[0].next_due_ns


@pytest.mark.parametrize(
    "status", [CapabilityStatus.UNKNOWN, CapabilityStatus.UNSUPPORTED]
)
def test_unsupported(status):
    catalog = ResolvedParameterCatalog((parameter("a", status=status),))
    with pytest.raises(ValueError):
        apply((), catalog, (PollingOverride("a", enabled=True),))


def test_atomic_invalid_batch():
    catalog, tasks = setup()
    with pytest.raises(ValueError):
        apply(
            tasks,
            catalog,
            (
                PollingOverride("a", target_hz=5),
                PollingOverride("missing", enabled=True),
            ),
        )
    assert tasks[0].interval_ns == 100_000_000
    assert catalog.get("a").definition.target_hz == 10


def test_duplicate_overrides():
    catalog, tasks = setup()
    with pytest.raises(ValueError):
        apply(tasks, catalog, (PollingOverride("a"), PollingOverride("a")))


@pytest.mark.parametrize("now", [-1, True, 0.0, None])
def test_invalid_time(now):
    catalog, tasks = setup()
    with pytest.raises(ValueError):
        apply(tasks, catalog, now=now)


def test_wrong_protocol():
    catalog, tasks = setup()
    with pytest.raises(ValueError):
        apply(tasks, catalog, protocol=Protocol.OBD)


def test_duplicate_tasks():
    catalog, tasks = setup()
    with pytest.raises(ValueError):
        apply((tasks[0], tasks[0]), catalog)


def test_stale_metadata():
    catalog, tasks = setup()
    stale = replace(tasks[0].parameter, reason="different evidence")
    with pytest.raises(ValueError):
        apply((replace(tasks[0], parameter=stale),), catalog)


def test_absent_frequency_requires_enable():
    catalog, _ = setup()
    with pytest.raises(ValueError):
        apply((), catalog, (PollingOverride("a", target_hz=5),))


def test_disable_with_frequency():
    catalog, tasks = setup()
    with pytest.raises(ValueError):
        apply(tasks, catalog, (PollingOverride("a", enabled=False, target_hz=5),))
