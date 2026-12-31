"""Read a group of SSM2 addresses through manual ISO 15765-2 segmentation.

The measured adapter refuses a body longer than seven bytes in ``ATCAF1`` and
accepts the same bytes as first and continuation frames in ``ATCAF0``. The ECU
answers the first frame with a flow control and keeps that window for about a
second, so the continuation has to follow at once.

The operation is deliberately narrow: two to four one-byte addresses, one
exchange, no repetitions, no automatic fallback to the single-read path. When
the ECU asks to wait, reports an overflow, or answers too late, the exchange
stops instead of guessing.
"""

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from time import perf_counter

from subaru_mcp.elm.driver import (
    ElmEmptyResponse,
    ElmProtocolError,
    ElmResponseError,
)
from subaru_mcp.ssm.codec import SsmCodecError, decode_read, encode_read
from subaru_mcp.ssm.isotp import (
    FlowControl,
    FlowStatus,
    IsotpError,
    encode_frames,
    frame_hex,
    parse_flow_control,
    parse_frame_line,
    parse_single_frame,
)
from subaru_mcp.ssm.transport import SsmElmSession

# A continuation between two others is answered with nothing, so its window is
# as short as the adapter allows; the completed request needs the longest one.
TIMEOUT_INTERMEDIATE = "ATST 0A"
TIMEOUT_FINAL = "ATST FF"
TIMEOUT_RESTORE = "ATST 32"

MIN_SEGMENTED_ADDRESSES = 2
MAX_SEGMENTED_ADDRESSES = 4
FLOW_CONTROL_WINDOW_SECONDS = 0.9


class SegmentedStatus(StrEnum):
    OK = "ok"
    REJECTED = "rejected"
    NO_FLOW_CONTROL = "no_flow_control"
    FLOW_CONTROL_WAIT = "flow_control_wait"
    FLOW_CONTROL_OVERFLOW = "flow_control_overflow"
    FLOW_CONTROL_BLOCK = "flow_control_block"
    WINDOW_MISSED = "window_missed"
    NO_ANSWER = "no_answer"
    BAD_ANSWER = "bad_answer"


@dataclass(frozen=True)
class SegmentedResult:
    status: SegmentedStatus
    addresses: tuple[int, ...]
    values: bytes
    frames_sent: int
    flow_control: FlowControl | None
    latency_ms: float | None
    outcomes: tuple[str, ...] = ()
    timeouts: tuple[str, ...] = ()
    # The exchange may succeed while the adapter keeps the manual framing: it
    # is then the caller's business to stop using this session.
    restore_failed: bool = False
    # Frame-level timestamps in milliseconds from the start of the exchange:
    # when the configuration finished, when each frame was sent, when the flow
    # control and the answer came, which adapter window was set and when the
    # restore ran. Empty unless the exchange reached the recorder.
    timings: tuple[tuple[str, float], ...] = ()

    @property
    def ok(self) -> bool:
        return self.status is SegmentedStatus.OK


def _validated_addresses(addresses: Sequence[int]) -> tuple[int, ...]:
    if not isinstance(addresses, Sequence) or isinstance(
        addresses, (str, bytes, bytearray)
    ):
        raise SsmCodecError("Expected a sequence of integer addresses")
    ordered = tuple(addresses)
    if not MIN_SEGMENTED_ADDRESSES <= len(ordered) <= MAX_SEGMENTED_ADDRESSES:
        raise SsmCodecError(
            f"Expected {MIN_SEGMENTED_ADDRESSES} to {MAX_SEGMENTED_ADDRESSES} addresses"
        )
    if len(set(ordered)) != len(ordered):
        raise SsmCodecError("Expected distinct addresses")
    for address in ordered:
        if type(address) is not int or not 0 <= address <= 0xFFFFFF:
            raise SsmCodecError("Expected a 24-bit integer address")
    return ordered


class SegmentedGroupRead:
    """One manual multi-frame read over an already configured CAN session."""

    def __init__(
        self,
        session: SsmElmSession,
        addresses: Sequence[int],
        *,
        window: float = FLOW_CONTROL_WINDOW_SECONDS,
        clock: Callable[[], float] = perf_counter,
        mark_clock: Callable[[], float] | None = None,
    ) -> None:
        if not 0 < window <= 5:
            raise ValueError("window must be positive and short")
        self._addresses = _validated_addresses(addresses)
        if not isinstance(session, SsmElmSession):
            raise TypeError("Expected an SSM adapter session")
        self._session = session
        self._frames = encode_frames(encode_read(list(self._addresses)))
        self._window = window
        self._clock = clock
        # Diagnostics must not disturb the exchange: the marks read their own
        # clock, so an injected decision clock is called as often as before.
        self._mark_clock = perf_counter if mark_clock is None else mark_clock

    @property
    def frames(self) -> tuple[bytes, ...]:
        return self._frames

    async def read(self) -> SegmentedResult:
        driver = self._session.driver
        owner = self._session._owner
        started = self._mark_clock()
        events: list[tuple[str, float]] = []

        def mark(label: str) -> None:
            events.append((label, round((self._mark_clock() - started) * 1000.0, 1)))

        await self._session.configure_can()
        for command in ("ATCAF0", "ATSH7E0", "ATCRA7E8"):
            if await driver.ssm_caf0_config_command(command, _owner=owner) != ("OK",):
                raise ElmProtocolError("Manual framing configuration refused")
        mark("configured")
        restored = True
        result: SegmentedResult | None = None
        try:
            driver._bind_ssm_frames(
                owner, frozenset(frame_hex(frame) for frame in self._frames)
            )
            result = await self._exchange(mark)
        finally:
            try:
                mark("restore_start")
                await driver.ssm_caf0_config_command(TIMEOUT_RESTORE, _owner=owner)
                mark("restore_timeout")
                await driver.ssm_caf0_config_command("ATCAF1", _owner=owner)
                mark("restore_caf1")
            except (Exception, asyncio.CancelledError):  # noqa: BLE001
                # The answer is already known, but the adapter is left in manual
                # framing: the caller has to see that and stop using the session.
                restored = False
                mark("restore_failed")
        if result is None:  # pragma: no cover - _exchange always returns or raises
            raise ElmProtocolError("Segmented exchange produced no result")
        if not restored:
            result = replace(result, restore_failed=True)
        return replace(result, timings=tuple(events))

    async def _exchange(self, mark: Callable[[str], None]) -> SegmentedResult:
        first, *rest = self._frames
        sent_at = self._clock()
        try:
            lines = await self._send(frame_hex(first))
            mark("first_answered")
        except ElmResponseError as error:
            status = (
                SegmentedStatus.REJECTED
                if str(error) == "?"
                else SegmentedStatus.NO_FLOW_CONTROL
            )
            mark(f"first_{'rejected' if str(error) == '?' else 'no_data'}")
            return self._result(status)
        except (ElmProtocolError, TimeoutError):
            mark("first_timeout")
            return self._result(SegmentedStatus.NO_FLOW_CONTROL)

        try:
            flow = parse_flow_control(parse_frame_line(lines[0]))
        except IsotpError:
            mark("first_bad_answer")
            return self._result(SegmentedStatus.BAD_ANSWER)
        mark("flow_control")
        if flow.status is FlowStatus.WAIT:
            mark("flow_wait")
            return self._result(SegmentedStatus.FLOW_CONTROL_WAIT, flow_control=flow)
        if flow.status is FlowStatus.OVERFLOW:
            mark("flow_overflow")
            return self._result(
                SegmentedStatus.FLOW_CONTROL_OVERFLOW, flow_control=flow
            )
        if self._clock() - sent_at > self._window:
            mark("window_missed")
            return self._result(SegmentedStatus.WINDOW_MISSED, flow_control=flow)

        if flow.block_size and len(rest) > 1:
            # The ECU wants another flow control inside the transfer; refuse
            # instead of sending a frame it is not ready for.
            mark("flow_block")
            return self._result(SegmentedStatus.FLOW_CONTROL_BLOCK, flow_control=flow)

        separation = flow.separation_seconds
        frames_sent = 1
        outcomes = ["flow_control"]
        timeouts: list[str] = []
        answer: tuple[str, ...] | None = None
        for index, frame in enumerate(rest):
            if separation:
                await asyncio.sleep(separation)
            final = index == len(rest) - 1
            # The ECU answers only the completed request, and for a body of
            # four addresses that answer comes later than the adapter's default
            # window. The gap between continuations must stay short, though.
            wanted = TIMEOUT_FINAL if final else TIMEOUT_INTERMEDIATE
            if not timeouts or timeouts[-1] != wanted:
                await self._set_timeout(wanted)
                timeouts.append(wanted)
                mark(f"window:{wanted}")
            mark(f"frame{index + 1}_sent")
            try:
                answer = await self._send(frame_hex(frame))
                outcomes.append("answered")
                mark(f"frame{index + 1}_answered")
            except ElmEmptyResponse:
                # The adapter saw a prompt without a data line: nothing came
                # back for this frame, which is normal between continuations.
                outcomes.append("silence")
                mark(f"frame{index + 1}_silence")
                answer = None
                if final:
                    return self._result(
                        SegmentedStatus.NO_ANSWER,
                        flow_control=flow,
                        frames_sent=frames_sent + 1,
                        outcomes=tuple(outcomes),
                    )
            except ElmResponseError as error:
                # A silent gap between continuation frames is normal: the ECU
                # only answers the completed request.
                answer_outcome = "rejected" if str(error) == "?" else "no_data"
                mark(f"frame{index + 1}_{answer_outcome}")
                if final:
                    return self._result(
                        SegmentedStatus.REJECTED
                        if answer_outcome == "rejected"
                        else SegmentedStatus.NO_ANSWER,
                        flow_control=flow,
                        frames_sent=frames_sent + 1,
                        outcomes=tuple(outcomes) + (answer_outcome,),
                        timeouts=tuple(timeouts),
                    )
                outcomes.append(
                    "silence" if answer_outcome == "no_data" else answer_outcome
                )
                answer = None
            except (ElmProtocolError, TimeoutError):
                mark(f"frame{index + 1}_timeout")
                return self._result(
                    SegmentedStatus.NO_ANSWER,
                    flow_control=flow,
                    frames_sent=frames_sent + 1,
                    outcomes=tuple(outcomes) + ("timeout",),
                )
            frames_sent += 1
        latency_ms = (self._clock() - sent_at) * 1000.0
        mark("exchange_end")
        if answer is None:
            return self._result(
                SegmentedStatus.NO_ANSWER,
                flow_control=flow,
                frames_sent=frames_sent,
                outcomes=tuple(outcomes),
                timeouts=tuple(timeouts),
            )
        try:
            body = parse_single_frame(parse_frame_line(answer[0]))
            decode_read(body, count=len(self._addresses))
        except (IsotpError, SsmCodecError):
            return self._result(
                SegmentedStatus.BAD_ANSWER,
                flow_control=flow,
                frames_sent=frames_sent,
                latency_ms=latency_ms,
                outcomes=tuple(outcomes),
                timeouts=tuple(timeouts),
            )
        return SegmentedResult(
            status=SegmentedStatus.OK,
            addresses=self._addresses,
            values=body[1:],
            frames_sent=frames_sent,
            flow_control=flow,
            latency_ms=latency_ms,
            outcomes=tuple(outcomes),
            timeouts=tuple(timeouts),
        )

    async def _set_timeout(self, command: str) -> None:
        try:
            answer = await self._session.driver.ssm_caf0_config_command(
                command, _owner=self._session._owner
            )
        except ElmResponseError as exc:
            raise ElmProtocolError("Adapter timeout was not accepted") from exc
        if answer != ("OK",):
            raise ElmProtocolError("Adapter timeout was not accepted")

    async def _send(self, frame: str) -> tuple[str, ...]:
        return await self._session.driver.ssm_can_frame(
            frame, _owner=self._session._owner
        )

    def _result(
        self,
        status: SegmentedStatus,
        *,
        flow_control: FlowControl | None = None,
        frames_sent: int = 1,
        latency_ms: float | None = None,
        outcomes: tuple[str, ...] = ("flow_control",),
        timeouts: tuple[str, ...] = (),
    ) -> SegmentedResult:
        return SegmentedResult(
            status=status,
            addresses=self._addresses,
            values=b"",
            frames_sent=frames_sent,
            flow_control=flow_control,
            latency_ms=latency_ms,
            outcomes=outcomes,
        )
