from dataclasses import FrozenInstanceError, replace

import pytest
from test_polling_configuration import apply, parameter, setup

from subaru_mcp.registry.capability import CapabilityStatus
from subaru_mcp.registry.model import Priority, Protocol
from subaru_mcp.registry.resolved_catalog import ResolvedParameterCatalog
from subaru_mcp.scheduler.configuration import PollingOverride
from subaru_mcp.scheduler.deadline import advance_deadline, next_wakeup_ns
from subaru_mcp.scheduler.model import build_schedule
from subaru_mcp.scheduler.selection import select_next


def test_override_frozen():
    override = PollingOverride("a", target_hz=5)
    with pytest.raises(FrozenInstanceError):
        override.target_hz = 2


@pytest.mark.parametrize("hz", [0.001, 3, 1e9])
def test_frequency_boundaries(hz):
    catalog, tasks = setup()
    now = 10**100
    result = apply(tasks, catalog, (PollingOverride("a", target_hz=hz),), now=now)
    numerator, denominator = hz.as_integer_ratio()
    interval = -(-(10**9 * denominator) // numerator)
    assert result[0].next_due_ns == now + interval
    assert result[0].interval_ns == interval


def test_idempotent_batch():
    catalog, tasks = setup()
    overrides = (
        PollingOverride("a", target_hz=3, priority=Priority.LOW),
        PollingOverride("b", enabled=False),
        PollingOverride("c", enabled=True),
    )
    first = apply(tasks, catalog, overrides)
    second = apply(first, catalog, overrides, now=10**12)
    assert all(a is b for a, b in zip(first, second, strict=True))


def test_reenable_defaults():
    catalog, tasks = setup()
    changed = apply(
        tasks, catalog, (PollingOverride("a", target_hz=3, priority=Priority.LOW),)
    )
    reduced = apply(changed, catalog, (PollingOverride("a", enabled=False),))
    restored = apply(reduced, catalog, (PollingOverride("a", enabled=True),))
    assert restored[-1].parameter == catalog.get("a")
    assert restored[-1].next_due_ns == 450_000_000


@pytest.mark.parametrize(
    "status", [CapabilityStatus.UNKNOWN, CapabilityStatus.UNSUPPORTED]
)
def test_reject_stale_capability(status):
    catalog, tasks = setup()
    changed = ResolvedParameterCatalog(
        (replace(catalog.get("a"), status=status), *catalog.parameters()[1:])
    )
    with pytest.raises(ValueError):
        apply(tasks, changed, (PollingOverride("a", enabled=False),))


def test_atomic_late_failure():
    catalog, tasks = setup()
    before = catalog.parameters()
    with pytest.raises(ValueError):
        apply(
            tasks,
            catalog,
            (
                PollingOverride("a", enabled=False),
                PollingOverride("b", target_hz=2),
                PollingOverride("c", enabled=False, priority=Priority.LOW),
            ),
        )
    assert catalog.parameters() == before
    assert all(t.parameter is p for t, p in zip(tasks, before, strict=True))


@pytest.mark.parametrize("protocol", [Protocol.SSM, Protocol.OBD])
def test_scheduler_cycle(protocol):
    other = Protocol.OBD if protocol is Protocol.SSM else Protocol.SSM
    catalog = ResolvedParameterCatalog(
        (
            parameter("a", protocol),
            parameter("b", protocol),
            parameter("foreign", other),
        )
    )
    tasks = build_schedule(catalog, protocol=protocol, start_ns=0)
    for i in range(100):
        now = next_wakeup_ns(tasks, now_ns=i * 300_000_000)
        selected = select_next(tasks, now_ns=now)
        updated = advance_deadline(selected, completed_ns=now + 50_000_000)
        tasks = tuple(updated if t is selected else t for t in tasks)
        tasks = apply(
            tasks,
            catalog,
            (
                PollingOverride("a", target_hz=5 if i % 2 else 10),
                PollingOverride("b", priority=Priority.HIGH),
            ),
            now=now + 50_000_000,
            protocol=protocol,
        )
        assert len(tasks) == 2
        assert all(t.parameter.definition.protocol is protocol for t in tasks)
    with pytest.raises(ValueError):
        apply(
            tasks,
            catalog,
            (PollingOverride("foreign", enabled=True),),
            protocol=protocol,
        )


def test_large_catalog_order():
    catalog = ResolvedParameterCatalog(parameter(f"p{i}") for i in range(500))
    overrides = tuple(
        PollingOverride(f"p{i}", enabled=True) for i in reversed(range(500))
    )
    tasks = apply((), catalog, overrides)
    assert tuple(t.parameter for t in tasks) == catalog.parameters()
    assert all(t.next_due_ns == 450_000_000 for t in tasks)
