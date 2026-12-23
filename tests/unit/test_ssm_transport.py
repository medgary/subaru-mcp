import pytest

from subaru_mcp.elm.driver import ElmCommandRejected, ElmDriver, ElmProtocolError
from subaru_mcp.ssm.transport import SsmElmSession


class ScriptedTransport:
    def __init__(self, replies: list[bytes]) -> None:
        self.replies = iter(replies)
        self.writes: list[bytes] = []
        self.closed = False

    async def write(self, data: bytes) -> None:
        self.writes.append(data)

    async def read(self, size: int) -> bytes:
        return next(self.replies, b"")

    async def close(self) -> None:
        self.closed = True


COMMANDS = [b"ATSP6\r", b"ATCAF1\r", b"ATH0\r", b"ATSH7E0\r", b"ATCRA7E8\r"]


@pytest.mark.asyncio
async def test_configure_can() -> None:
    transport = ScriptedTransport([b"OK\r>"] * 5)
    session = SsmElmSession(ElmDriver(transport))
    await session.configure_can()
    assert transport.writes == COMMANDS
    assert not transport.closed


@pytest.mark.asyncio
@pytest.mark.parametrize("index", range(5))
async def test_configuration_failure(index: int) -> None:
    transport = ScriptedTransport([b"OK\r>"] * index + [b"WRONG\r>"])
    session = SsmElmSession(ElmDriver(transport))
    with pytest.raises(ElmProtocolError):
        await session.configure_can()
    assert transport.writes == COMMANDS[: index + 1]
    assert transport.closed


@pytest.mark.asyncio
async def test_close() -> None:
    transport = ScriptedTransport([])
    session = SsmElmSession(ElmDriver(transport))
    await session.close()
    await session.close()
    assert transport.closed
    assert not transport.writes


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "command", ["ATSP6", "ATSH7E0", "ATCRA7E8", "AA", "A8000000D9", "B0000000"]
)
async def test_existing_allowlists(command: str) -> None:
    transport = ScriptedTransport([])
    driver = ElmDriver(transport)
    for exchange in (driver.command, driver.protocol_command, driver.obd_command):
        with pytest.raises(ElmCommandRejected):
            await exchange(command)
    assert not transport.writes
