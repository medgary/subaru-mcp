"""Frame-level diagnostics: what a series failure has to be explained with."""

import asyncio
import contextlib
from collections.abc import Mapping

import pytest
from ssm_policy_fixtures import scripted_policy

from subaru_mcp.elm.driver import ElmCommandRejected, ElmDriver
from subaru_mcp.ssm.can import SsmCanTransport
from subaru_mcp.ssm.codec import decode_init
from subaru_mcp.ssm.group import SsmGroupReadPolicy
from subaru_mcp.ssm.segmented import SegmentedGroupRead, SegmentedStatus
from subaru_mcp.ssm.transport import SsmElmSession

IDENTITY_HEX = "EA313233414243444501"
IDENTITY = decode_init(bytes.fromhex(IDENTITY_HEX), is_can=True)

BASE: dict[str, str] = {
    "ATSP6": "OK",
    "ATCAF1": "OK",
    "ATCAF0": "OK",
    "ATH0": "OK",
    "ATSH7E0": "OK",
    "ATCRA7E8": "OK",
    "ATST 0A": "OK",
    "ATST FF": "OK",
    "ATST 32": "OK",
    "AA": IDENTITY_HEX,
}

TWO_ADDRESSES = {
    "1008A8000000D900": "30 00 00 00 00 00 00 00",
    "2100D80000000000": "03 E8 03 04 00 00 00 00",
}

# The middle continuation is answered with nothing, as the reference car does;
# the last one has to carry the answer.
FOUR_ADDRESSES = {
    "100EA8000000D900": "30 00 00 00 00 00 00 00",
    "2100D80000070000": "NO DATA",
    "2208000000000000": "05 E8 03 04 05 06 00 00",
}


class AdapterTransport:
    def __init__(self, answers: Mapping[str, str]) -> None:
        self.answers = {command.upper(): answer for command, answer in answers.items()}
        self.writes: list[str] = []
        self._pending = b""
        self.connection_generation = 0
        self.connected = False
        self.close_calls = 0

    async def connect(self) -> None:
        self.connected = True
        self.connection_generation += 1

    async def close(self) -> None:
        self.connected = False
        self.close_calls += 1

    async def write(self, data: bytes) -> None:
        command = data.decode("ascii").strip()
        self.writes.append(command)
        answer = self.answers.get(command.upper(), "?")
        self._pending += f"{command}\r{answer}\r\r>".encode("ascii")
        await asyncio.sleep(0)

    async def read(self, max_bytes: int = 4096) -> bytes:
        await asyncio.sleep(0)
        if not self._pending:
            await asyncio.sleep(60)
        chunk, self._pending = self._pending[:max_bytes], self._pending[max_bytes:]
        return chunk


def _policy(*grants: tuple[int, ...]) -> SsmGroupReadPolicy:
    return SsmGroupReadPolicy(
        read_policy=scripted_policy(addresses=(0xD9, 0xD8, 0x000007, 0x000008)),
        grants=frozenset(grants),
    )


def _transport(grants: tuple[tuple[int, ...], ...], answers: Mapping[str, str]):
    wire = AdapterTransport({**BASE, **answers})
    session = SsmElmSession(ElmDriver(wire, timeout=5.0), group_policy=_policy(*grants))
    return SsmCanTransport(session), wire


async def _read(transport, addresses):
    await transport.initialize()
    try:
        return await transport.read_group(addresses)
    finally:
        with contextlib.suppress(Exception):
            await transport.close()


class StepClock:
    """A decision clock that hands out one scripted value per call."""

    def __init__(self, steps: list[float]) -> None:
        self.steps = steps
        self.calls = 0

    def __call__(self) -> float:
        index = min(self.calls, len(self.steps) - 1)
        self.calls += 1
        return self.steps[index]


def _labels(result) -> list[str]:
    return [label for label, _ in result.timings]


def test_a_successful_exchange_is_recorded_mark_by_mark() -> None:
    transport, _ = _transport(((0xD9, 0xD8),), TWO_ADDRESSES)
    result = asyncio.run(_read(transport, (0xD9, 0xD8)))
    assert result.status is SegmentedStatus.OK
    labels = _labels(result)
    for expected in (
        "configured",
        "first_answered",
        "flow_control",
        "frame1_answered",
        "exchange_end",
        "restore_start",
        "restore_timeout",
        "restore_caf1",
    ):
        assert expected in labels, labels
    assert labels.index("configured") < labels.index("first_answered")
    assert labels.index("flow_control") < labels.index("frame1_answered")
    assert labels.index("exchange_end") < labels.index("restore_start")
    assert labels.index("restore_timeout") < labels.index("restore_caf1")


def test_marks_do_not_consume_the_decision_clock() -> None:
    """Diagnostics must leave the exchange exactly as it was."""
    clock = StepClock([0.0, 1.5])
    wire = AdapterTransport({**BASE, **TWO_ADDRESSES})
    read = SegmentedGroupRead(
        SsmElmSession(ElmDriver(wire, timeout=5.0)),
        (0xD9, 0xD8),
        clock=clock,
        window=0.9,
    )
    result = asyncio.run(read.read())
    assert result.status is SegmentedStatus.WINDOW_MISSED
    # The window decision reads the injected clock exactly twice: the send
    # timestamp and the comparison. Marks use their own clock.
    assert clock.calls == 2
    assert _labels(result)


def test_marks_are_monotonic_and_never_negative() -> None:
    transport, _ = _transport(((0xD9, 0xD8),), TWO_ADDRESSES)
    result = asyncio.run(_read(transport, (0xD9, 0xD8)))
    values = [value for _, value in result.timings]
    assert values == sorted(values)
    assert all(value >= 0 for value in values)


def test_the_window_of_each_continuation_is_visible() -> None:
    transport, _ = _transport(((0xD9, 0xD8, 0x000007, 0x000008),), FOUR_ADDRESSES)
    result = asyncio.run(_read(transport, (0xD9, 0xD8, 0x000007, 0x000008)))
    assert result.status is SegmentedStatus.OK
    labels = _labels(result)
    # The middle frame keeps the short window, the last one gets the long window.
    assert labels.index("window:ATST 0A") < labels.index("frame1_no_data")
    assert labels.index("window:ATST 0A") < labels.index("window:ATST FF")
    assert labels.index("frame1_no_data") < labels.index("window:ATST FF")
    assert labels.index("window:ATST FF") < labels.index("frame2_answered")


def test_the_answer_that_never_came_is_recorded_where_it_stopped() -> None:
    answers = dict(FOUR_ADDRESSES)
    answers["2208000000000000"] = "NO DATA"
    transport, _ = _transport(((0xD9, 0xD8, 0x000007, 0x000008),), answers)
    result = asyncio.run(_read(transport, (0xD9, 0xD8, 0x000007, 0x000008)))
    assert result.status is SegmentedStatus.NO_ANSWER
    labels = _labels(result)
    assert "window:ATST FF" in labels
    assert labels.index("window:ATST FF") < labels.index("frame2_no_data")
    assert "exchange_end" not in labels


def test_a_failed_restore_is_recorded_after_the_answer() -> None:
    answers = dict(TWO_ADDRESSES)
    answers["ATST 32"] = "?"
    transport, _ = _transport(((0xD9, 0xD8),), answers)
    result = asyncio.run(_read(transport, (0xD9, 0xD8)))
    assert result.restored is False
    labels = _labels(result)
    assert labels.index("exchange_end") < labels.index("restore_start")
    assert "restore_failed" in labels
    assert "restore_caf1" not in labels


def test_a_refused_group_sends_nothing_at_all() -> None:
    transport, wire = _transport((), TWO_ADDRESSES)
    with pytest.raises(ElmCommandRejected):
        asyncio.run(_read(transport, (0xD9, 0xD8)))
    assert not any(
        write.upper().startswith(("1008A8", "100EA8")) for write in wire.writes
    )
