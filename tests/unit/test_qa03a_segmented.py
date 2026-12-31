import asyncio
from collections.abc import Mapping

import pytest

from subaru_mcp.elm.driver import ElmCommandRejected, ElmDriver, ElmProtocolError
from subaru_mcp.ssm.codec import SsmCodecError
from subaru_mcp.ssm.segmented import (
    SegmentedGroupRead,
    SegmentedStatus,
)
from subaru_mcp.ssm.transport import SsmElmSession

_IDENTITY = "EA A2 10 11 51 42 58 40 07 F3"

_BASE: dict[str, str] = {
    "ATE0": "OK",
    "ATL0": "OK",
    "ATS0": "OK",
    "ATSP6": "OK",
    "ATCAF1": "OK",
    "ATCAF0": "OK",
    "ATH0": "OK",
    "ATSH7E0": "OK",
    "ATST 0A": "OK",
    "ATST FF": "OK",
    "ATST 32": "OK",
    "ATCRA7E8": "OK",
    "AA": _IDENTITY,
}


class AdapterTransport:
    """Scripted adapter: one canned answer per command text."""

    def __init__(self, answers: Mapping[str, str]) -> None:
        self.answers = {command.upper(): answer for command, answer in answers.items()}
        self.writes: list[str] = []
        self._pending = b""
        self.connection_generation = 0
        self.connected = False

    async def connect(self) -> None:
        self.connected = True
        self.connection_generation += 1

    async def close(self) -> None:
        self.connected = False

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


class StepClock:
    def __init__(self, steps: list[float]) -> None:
        self.steps = steps
        self.calls = 0

    def __call__(self) -> float:
        index = min(self.calls, len(self.steps) - 1)
        self.calls += 1
        return self.steps[index]


def _answers(**extra: str) -> dict[str, str]:
    return {**_BASE, **extra}


async def _read(addresses: list[int], transport: AdapterTransport, **kwargs: object):
    driver = ElmDriver(transport, timeout=5.0)
    for command in ("ATE0", "ATL0", "ATS0"):
        await driver.command(command)
    session = SsmElmSession(driver)
    read = SegmentedGroupRead(session, addresses, **kwargs)  # type: ignore[arg-type]
    result = await read.read()
    assert transport.writes[-1] == "ATCAF1", "framing must be restored"
    return result, transport.writes


@pytest.mark.asyncio
async def test_group_of_two_reads_both_values() -> None:
    transport = AdapterTransport(
        _answers(
            **{
                "1008A80000000700": "30 00 00 00 00 00 00 00",
                "2100080000000000": "03 E8 00 2F 00 00 00 00",
            }
        )
    )
    result, writes = await _read([0x000007, 0x000008], transport)
    assert result.status is SegmentedStatus.OK
    assert result.values == b"\x00\x2f"
    assert result.frames_sent == 2
    assert result.flow_control is not None and result.flow_control.block_size == 0
    assert result.latency_ms is not None
    assert writes[:5] == ["ATE0", "ATL0", "ATS0", "ATSP6", "ATCAF1"]
    assert "ATCAF0" in writes
    assert writes.index("ATCAF0") < writes.index("1008A80000000700")
    assert writes.index("1008A80000000700") < writes.index("2100080000000000")


@pytest.mark.asyncio
async def test_wait_stops_before_the_second_frame() -> None:
    transport = AdapterTransport(
        _answers(**{"1008A80000000700": "31 00 00 00 00 00 00 00"})
    )
    result, writes = await _read([0x000007, 0x000008], transport)
    assert result.status is SegmentedStatus.FLOW_CONTROL_WAIT
    assert "2100080000000000" not in writes
    assert result.frames_sent == 1


@pytest.mark.asyncio
async def test_overflow_stops_before_the_second_frame() -> None:
    transport = AdapterTransport(
        _answers(**{"1008A80000000700": "32 00 00 00 00 00 00 00"})
    )
    result, writes = await _read([0x000007, 0x000008], transport)
    assert result.status is SegmentedStatus.FLOW_CONTROL_OVERFLOW
    assert "2100080000000000" not in writes


@pytest.mark.asyncio
async def test_missing_flow_control_is_not_a_try_again() -> None:
    transport = AdapterTransport(_answers(**{"1008A80000000700": "NO DATA"}))
    result, writes = await _read([0x000007, 0x000008], transport)
    assert result.status is SegmentedStatus.NO_FLOW_CONTROL
    assert writes.count("1008A80000000700") == 1
    assert "2100080000000000" not in writes


@pytest.mark.asyncio
async def test_rejection_at_the_first_frame() -> None:
    transport = AdapterTransport(_answers(**{"1008A80000000700": "?"}))
    result, _ = await _read([0x000007, 0x000008], transport)
    assert result.status is SegmentedStatus.REJECTED


@pytest.mark.asyncio
async def test_late_flow_control_keeps_the_second_frame_back() -> None:
    transport = AdapterTransport(
        _answers(**{"1008A80000000700": "30 00 00 00 00 00 00 00"})
    )
    clock = StepClock([0.0, 1.5])
    result, writes = await _read(
        [0x000007, 0x000008], transport, clock=clock, window=0.9
    )
    assert result.status is SegmentedStatus.WINDOW_MISSED
    assert "2100080000000000" not in writes


@pytest.mark.asyncio
async def test_silence_between_continuations_is_tolerated() -> None:
    transport = AdapterTransport(
        _answers(
            **{
                "100EA80000000700": "30 00 00 00 00 00 00 00",
                "2100080000090000": "NO DATA",
                "220A000000000000": "05 E8 00 2F 31 40 00 00",
            }
        )
    )
    result, writes = await _read([0x000007, 0x000008, 0x000009, 0x00000A], transport)
    assert result.status is SegmentedStatus.OK
    assert result.values == b"\x00\x2f\x31\x40"
    assert result.frames_sent == 3
    assert result.outcomes == ("flow_control", "silence", "answered")
    assert writes.index("2100080000090000") < writes.index("220A000000000000")


@pytest.mark.asyncio
async def test_silence_on_the_last_frame_is_no_answer() -> None:
    transport = AdapterTransport(
        _answers(
            **{
                "100EA80000000700": "30 00 00 00 00 00 00 00",
                "2100080000090000": "NO DATA",
                "220A000000000000": "",
            }
        )
    )
    result, _ = await _read([0x000007, 0x000008, 0x000009, 0x00000A], transport)
    assert result.status is SegmentedStatus.NO_ANSWER
    assert result.outcomes == ("flow_control", "silence", "silence")


@pytest.mark.asyncio
async def test_rejection_on_the_last_frame_is_reported_as_rejected() -> None:
    transport = AdapterTransport(
        _answers(
            **{
                "100EA80000000700": "30 00 00 00 00 00 00 00",
                "2100080000090000": "NO DATA",
                "220A000000000000": "?",
            }
        )
    )
    result, _ = await _read([0x000007, 0x000008, 0x000009, 0x00000A], transport)
    assert result.status is SegmentedStatus.REJECTED
    assert result.outcomes == ("flow_control", "silence", "rejected")


@pytest.mark.asyncio
async def test_block_size_with_two_continuations_is_refused() -> None:
    transport = AdapterTransport(
        _answers(**{"100EA80000000700": "30 01 00 00 00 00 00 00"})
    )
    result, writes = await _read([0x000007, 0x000008, 0x000009, 0x00000A], transport)
    assert result.status is SegmentedStatus.FLOW_CONTROL_BLOCK
    assert "2100080000090000" not in writes


@pytest.mark.asyncio
async def test_answer_without_the_read_opcode_is_refused() -> None:
    transport = AdapterTransport(
        _answers(
            **{
                "1008A80000000700": "30 00 00 00 00 00 00 00",
                "2100080000000000": "03 99 00 2F 00 00 00 00",
            }
        )
    )
    result, _ = await _read([0x000007, 0x000008], transport)
    assert result.status is SegmentedStatus.BAD_ANSWER
    assert result.values == b""


@pytest.mark.asyncio
async def test_short_answer_is_refused() -> None:
    transport = AdapterTransport(
        _answers(
            **{
                "1008A80000000700": "30 00 00 00 00 00 00 00",
                "2100080000000000": "02 E8 00 00 00 00 00 00",
            }
        )
    )
    result, _ = await _read([0x000007, 0x000008], transport)
    assert result.status is SegmentedStatus.BAD_ANSWER


@pytest.mark.asyncio
async def test_only_the_planned_frames_are_authorized() -> None:
    transport = AdapterTransport(_answers())
    driver = ElmDriver(transport, timeout=5.0)
    session = SsmElmSession(driver)
    read = SegmentedGroupRead(session, [0x000007, 0x000008])
    await session.configure_can()
    driver._bind_ssm_frames(
        session._owner, frozenset(frame.hex().upper() for frame in read.frames)
    )
    with pytest.raises(ElmCommandRejected):
        await driver.ssm_can_frame("3000000000000000", _owner=session._owner)
    with pytest.raises(ElmCommandRejected):
        await driver.ssm_can_frame("1008A80000000701", _owner=session._owner)
    await session.close()


@pytest.mark.asyncio
async def test_foreign_owner_cannot_send_frames() -> None:
    transport = AdapterTransport(_answers())
    driver = ElmDriver(transport, timeout=5.0)
    session = SsmElmSession(driver)
    read = SegmentedGroupRead(session, [0x000007, 0x000008])
    await session.configure_can()
    driver._bind_ssm_frames(
        session._owner, frozenset(frame.hex().upper() for frame in read.frames)
    )
    with pytest.raises(ElmProtocolError):
        await driver.ssm_can_frame("1008A80000000700", _owner=object())
    await session.close()


def test_address_limits() -> None:
    for addresses in ([0x000007], [0x000007, 0x000008, 0x000009, 0x00000A, 0x00000B]):
        with pytest.raises(SsmCodecError):
            SegmentedGroupRead(object(), addresses)  # type: ignore[arg-type]
    with pytest.raises(SsmCodecError):
        SegmentedGroupRead(object(), [0x000007, 0x000007])  # type: ignore[arg-type]
    with pytest.raises(SsmCodecError):
        SegmentedGroupRead(object(), [0x1000000, 0x000008])  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        SegmentedGroupRead("session", [0x000007, 0x000008])  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        SegmentedGroupRead(object(), [0x000007, 0x000008], window=0)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_silent_continuation_keeps_the_driver_alive() -> None:
    transport = AdapterTransport(
        _answers(
            **{
                "100EA80000000700": "30 00 00 00 00 00 00 00",
                "2100080000090000": "",
                "220A000000000000": "05 E8 00 2F 31 40 00 00",
            }
        )
    )
    result, _ = await _read([0x000007, 0x000008, 0x000009, 0x00000A], transport)
    assert result.status is SegmentedStatus.OK
    assert result.outcomes == ("flow_control", "silence", "answered")


@pytest.mark.asyncio
async def test_empty_answer_still_closes_a_plain_command() -> None:
    transport = AdapterTransport(_answers(ATI=""))
    driver = ElmDriver(transport, timeout=5.0)
    with pytest.raises(ElmProtocolError):
        await driver.command("ATI")
    assert transport.connected is False


@pytest.mark.asyncio
async def test_windows_follow_the_frame_role() -> None:
    transport = AdapterTransport(
        _answers(
            **{
                "100EA80000000700": "30 00 00 00 00 00 00 00",
                "2100080000090000": "NO DATA",
                "220A000000000000": "05 E8 00 2F 31 40 00 00",
            }
        )
    )
    result, writes = await _read([0x000007, 0x000008, 0x000009, 0x00000A], transport)
    assert result.timeouts == ("ATST 0A", "ATST FF")
    assert writes.index("ATST 0A") < writes.index("2100080000090000")
    assert writes.index("2100080000090000") < writes.index("ATST FF")
    assert writes.index("ATST FF") < writes.index("220A000000000000")
    assert writes[-2:] == ["ATST 32", "ATCAF1"], "both settings are restored"


@pytest.mark.asyncio
async def test_single_continuation_gets_the_long_window_only() -> None:
    transport = AdapterTransport(
        _answers(
            **{
                "100BA80000000700": "30 00 00 00 00 00 00 00",
                "2100080000090000": "04 E8 00 2F 31 00 00 00",
            }
        )
    )
    result, writes = await _read([0x000007, 0x000008, 0x000009], transport)
    assert result.status is SegmentedStatus.OK
    assert result.timeouts == ("ATST FF",)
    assert "ATST 0A" not in writes


@pytest.mark.asyncio
async def test_no_data_on_the_last_frame_is_not_called_a_rejection() -> None:
    transport = AdapterTransport(
        _answers(
            **{
                "100EA80000000700": "30 00 00 00 00 00 00 00",
                "2100080000090000": "NO DATA",
                "220A000000000000": "NO DATA",
            }
        )
    )
    result, _ = await _read([0x000007, 0x000008, 0x000009, 0x00000A], transport)
    assert result.status is SegmentedStatus.NO_ANSWER
    assert result.outcomes == ("flow_control", "silence", "no_data")


@pytest.mark.asyncio
async def test_refused_window_stops_the_exchange() -> None:
    answers = _answers(**{"1008A80000000700": "30 00 00 00 00 00 00 00"})
    answers["ATST FF"] = "?"
    transport = AdapterTransport(answers)
    driver = ElmDriver(transport, timeout=5.0)
    for command in ("ATE0", "ATL0", "ATS0"):
        await driver.command(command)
    session = SsmElmSession(driver)
    with pytest.raises(ElmProtocolError):
        await SegmentedGroupRead(session, [0x000007, 0x000008]).read()
    assert "2100080000000000" not in transport.writes
    assert transport.writes[-1] == "ATCAF1", "framing is restored anyway"


@pytest.mark.asyncio
async def test_short_answer_at_the_first_frame_is_bad_answer() -> None:
    transport = AdapterTransport(_answers(**{"1008A80000000700": "30 00 00 00"}))
    result, _ = await _read([0x000007, 0x000008], transport)
    assert result.status is SegmentedStatus.BAD_ANSWER
    assert "2100080000000000" not in transport.writes
