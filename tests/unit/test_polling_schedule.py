from dataclasses import FrozenInstanceError, replace

import pytest

from subaru_mcp.registry.capability import CapabilityStatus, ResolvedParameter
from subaru_mcp.registry.model import (
    Capability,
    ParameterDefinition,
    Priority,
    Protocol,
)
from subaru_mcp.registry.resolved_catalog import ResolvedParameterCatalog
from subaru_mcp.scheduler.model import PollingTask, build_schedule, period_ns

SSM = ParameterDefinition(
    "p70",
    "Roughness",
    "",
    Protocol.SSM,
    0xD9,
    1,
    "count",
    "identity",
    Capability(55, 4),
    Priority.CRITICAL,
    10,
    "synthetic",
)
OBD = ParameterDefinition(
    "rpm",
    "RPM",
    "",
    Protocol.OBD,
    12,
    2,
    "rpm",
    "obd_pid",
    None,
    Priority.CRITICAL,
    5,
    "synthetic",
)
SUPPORTED = ResolvedParameter(SSM, CapabilityStatus.SUPPORTED, "set")


@pytest.mark.parametrize(
    ("hz", "expected"),
    [
        (10, 100000000),
        (5, 200000000),
        (2, 500000000),
        (1, 1000000000),
        (3, 333333334),
        (0.5, 2000000000),
        (1000000000, 1),
    ],
)
def test_period(hz, expected):
    assert period_ns(hz) == expected


@pytest.mark.parametrize(
    "hz", [0, -1, True, "10", None, float("nan"), float("inf"), 1000000001]
)
def test_invalid_frequency(hz):
    with pytest.raises(ValueError):
        period_ns(hz)


def test_task():
    task = PollingTask(SUPPORTED, 100000000, 0)
    assert task.parameter is SUPPORTED
    assert task.interval_ns == 100000000
    assert task.next_due_ns == 0
    with pytest.raises(FrozenInstanceError):
        task.next_due_ns = 1


@pytest.mark.parametrize("interval", [0, -1, True, 100000000.0, 1])
def test_invalid_interval(interval):
    with pytest.raises(ValueError):
        PollingTask(SUPPORTED, interval, 0)


@pytest.mark.parametrize("due", [-1, True, 1.0, None])
def test_invalid_due(due):
    with pytest.raises(ValueError):
        PollingTask(SUPPORTED, 100000000, due)


@pytest.mark.parametrize(
    "status", [CapabilityStatus.UNKNOWN, CapabilityStatus.UNSUPPORTED]
)
def test_invalid_status(status):
    with pytest.raises(ValueError):
        PollingTask(replace(SUPPORTED, status=status), 100000000, 0)


def test_invalid_parameter():
    with pytest.raises(ValueError):
        PollingTask(SSM, 100000000, 0)


def test_schedule():
    other = replace(
        SUPPORTED,
        definition=replace(SSM, id="p63", priority=Priority.HIGH, target_hz=5),
    )
    unknown = replace(
        SUPPORTED, definition=replace(SSM, id="p64"), status=CapabilityStatus.UNKNOWN
    )
    unsupported = replace(
        SUPPORTED,
        definition=replace(SSM, id="p69"),
        status=CapabilityStatus.UNSUPPORTED,
    )
    obd = ResolvedParameter(OBD, CapabilityStatus.SUPPORTED, "set")
    catalog = ResolvedParameterCatalog([other, obd, unknown, SUPPORTED, unsupported])
    tasks = build_schedule(catalog, protocol=Protocol.SSM, start_ns=123)
    assert isinstance(tasks, tuple)
    assert [task.parameter for task in tasks] == [other, SUPPORTED]
    assert [task.interval_ns for task in tasks] == [200000000, 100000000]
    assert [task.next_due_ns for task in tasks] == [123, 123]
    assert build_schedule(catalog, protocol=Protocol.OBD, start_ns=123) == (
        PollingTask(obd, 200000000, 123),
    )


def test_empty():
    assert (
        build_schedule(ResolvedParameterCatalog(), protocol=Protocol.SSM, start_ns=0)
        == ()
    )


@pytest.mark.parametrize("start", [-1, True, 0.0, None])
def test_invalid_start(start):
    with pytest.raises(ValueError):
        build_schedule(
            ResolvedParameterCatalog(), protocol=Protocol.SSM, start_ns=start
        )


def test_invalid_protocol():
    with pytest.raises(ValueError):
        build_schedule(ResolvedParameterCatalog(), protocol="ssm", start_ns=0)


def test_invalid_catalog():
    with pytest.raises(ValueError):
        build_schedule([], protocol=Protocol.SSM, start_ns=0)


def test_multibyte():
    entry = replace(SUPPORTED, definition=replace(SSM, byte_length=2))
    with pytest.raises(ValueError):
        build_schedule(
            ResolvedParameterCatalog([entry]), protocol=Protocol.SSM, start_ns=0
        )
