"""A13: publication backpressure and graceful stop over loopback TCP."""

import asyncio

import pytest
from test_runtime_polling_configuration_final import PROTOCOLS, session

from subaru_mcp.collector.model import SessionState
from subaru_mcp.registry.model import Protocol
from subaru_mcp.telemetry.clock import ManualClock
from subaru_mcp.telemetry.model import TelemetrySample
from subaru_mcp.telemetry.quality import TelemetryRecord

DISCOVERY_COMMANDS = {
    (Protocol.OBD, "6"): ("ATE0", "ATL0", "ATS0", "0100"),
    (Protocol.SSM, "6"): ("ATSP6", "ATCAF1", "ATH0", "ATSH7E0", "ATCRA7E8", "AA"),
    (Protocol.SSM, "3"): ("ATSP3", "ATIB48", "ATH1", "ATBI", "ATSH8010F0", "01BF"),
}
CALLBACK_CLOCK_ADVANCE_NS = 20_000_000
TIMEOUT = 5


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol,code", PROTOCOLS)
@pytest.mark.parametrize(
    "stop_during_publication", [False, True], ids=["continue", "graceful-stop"]
)
async def test_ready_read_waits_for_publication(
    protocol: Protocol,
    code: str,
    stop_during_publication: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with session(protocol, code, start_with_both=True) as diagnostic:
        discovery = DISCOVERY_COMMANDS[protocol, code]
        assert diagnostic.server.commands == diagnostic.before == discovery
        clock = diagnostic.loop.clock
        assert isinstance(clock, ManualClock)
        first_command, second_command = diagnostic.commands
        first_read_history = (*discovery, first_command)
        publishing = asyncio.Event()
        release_publication = asyncio.Event()
        records: list[TelemetryRecord] = []
        completed: list[int] = []
        writes: list[tuple[bytes, tuple[int, ...]]] = []
        write = diagnostic.wire.write

        async def observe_write(data: bytes) -> None:
            # Observe the send before the simulator can receive or log it.
            writes.append((data, tuple(completed)))
            await write(data)

        monkeypatch.setattr(diagnostic.wire, "write", observe_write)

        async def consume(record: TelemetryRecord) -> None:
            records.append(record)
            if record.sequence == 0:
                publishing.set()
                await release_publication.wait()
                assert diagnostic.server.commands == first_read_history
            else:
                diagnostic.owner.request_stop()
            completed.append(record.sequence)

        running = asyncio.create_task(diagnostic.owner.run(consume))
        try:
            await asyncio.wait_for(publishing.wait(), TIMEOUT)
            diagnostic.assert_records(records, (0,))
            assert diagnostic.owner.snapshot().state is SessionState.RUNNING
            assert diagnostic.wire.connected

            clock.advance_ns(CALLBACK_CLOCK_ADVANCE_NS)
            first_task, second_task = diagnostic.loop.schedule()
            assert (
                second_task.next_due_ns < clock.monotonic_ns() < first_task.next_due_ns
            )
            first_write = (f"{first_command}\r".encode("ascii"), ())
            assert writes == [first_write]
            assert diagnostic.server.commands == first_read_history

            if stop_during_publication:
                diagnostic.owner.request_stop()
                assert not running.done()
                assert completed == diagnostic.closes == []
                assert diagnostic.wire.connected

            release_publication.set()
            await asyncio.wait_for(running, TIMEOUT)
        finally:
            release_publication.set()
            if not running.done():
                running.cancel()
                await asyncio.gather(running, return_exceptions=True)

        expected_indices = (0,) if stop_during_publication else (0, 1)
        expected_writes = [first_write]
        if not stop_during_publication:
            expected_writes.append((f"{second_command}\r".encode("ascii"), (0,)))
        assert writes == expected_writes
        assert all(isinstance(record, TelemetrySample) for record in records)
        assert completed == list(range(len(expected_indices)))
        diagnostic.assert_records(records, expected_indices)
        diagnostic.assert_finished(
            SessionState.STOPPED, expected_indices, 0, diagnostic.ids
        )
