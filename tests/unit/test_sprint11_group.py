import asyncio
from collections.abc import Mapping

import pytest
from ssm_policy_fixtures import scripted_policy

from subaru_mcp.elm.driver import ElmCommandRejected, ElmDriver, ElmProtocolError
from subaru_mcp.ssm.can import GroupReadResult, SsmCanTransport
from subaru_mcp.ssm.codec import decode_init
from subaru_mcp.ssm.group import (
    SsmGroupPolicyError,
    SsmGroupReadPolicy,
    validate_group,
)
from subaru_mcp.ssm.policy import SsmReadPolicy
from subaru_mcp.ssm.segmented import SegmentedStatus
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


def _policy(*grants: tuple[int, ...], addresses=(0xD9, 0xD8, 0x000007, 0x000008)):
    return SsmGroupReadPolicy(
        read_policy=scripted_policy(addresses=addresses),
        grants=frozenset(grants),
    )


def _transport(policy: SsmGroupReadPolicy | None, answers: Mapping[str, str]):
    wire = AdapterTransport({**BASE, **answers})
    session = SsmElmSession(ElmDriver(wire, timeout=5.0), group_policy=policy)
    return SsmCanTransport(session), wire


TWO_ADDRESS_EXCHANGE = {
    "1008A8000000D900": "30 00 00 00 00 00 00 00",
    "2100D80000000000": "03 E8 03 04 00 00 00 00",
}

FOUR_ADDRESS_EXCHANGE = {
    "100EA8000000D900": "30 00 00 00 00 00 00 00",
    "2100D80000070000": "NO DATA",
    "2208000000000000": "05 E8 03 04 05 06 00 00",
}


def test_frames_of_the_planned_groups() -> None:
    from subaru_mcp.ssm.isotp import frame_hex, request_frames

    assert [frame_hex(f) for f in request_frames([0xD9, 0xD8])] == [
        "1008A8000000D900",
        "2100D80000000000",
    ]
    assert [frame_hex(f) for f in request_frames([0xD9, 0xD8, 0x000007, 0x000008])] == [
        "100EA8000000D900",
        "2100D80000070000",
        "2208000000000000",
    ]


def test_empty_grants_switch_the_path_off() -> None:
    policy = SsmGroupReadPolicy(read_policy=scripted_policy())
    assert policy.resolve(IDENTITY) == frozenset()
    assert policy.permits(IDENTITY, (0xD9, 0xD8)) is False


def test_grant_requires_every_address_to_be_permitted_singly() -> None:
    policy = SsmGroupReadPolicy(
        read_policy=scripted_policy(addresses=(0xD9,)),
        grants=frozenset({(0xD9, 0xD8)}),
    )
    assert policy.resolve(IDENTITY) == frozenset()
    assert policy.permits(IDENTITY, (0xD9, 0xD8)) is False


def test_full_grant_is_resolved() -> None:
    policy = _policy((0xD9, 0xD8))
    assert policy.resolve(IDENTITY) == frozenset({(0xD9, 0xD8)})
    assert policy.permits(IDENTITY, (0xD9, 0xD8)) is True


def test_order_of_the_grant_matters() -> None:
    policy = _policy((0xD9, 0xD8))
    assert policy.permits(IDENTITY, (0xD9, 0xD8)) is True
    assert policy.permits(IDENTITY, (0xD8, 0xD9)) is False


def test_a_group_is_not_composed_from_single_rights() -> None:
    policy = _policy((0xD9, 0xD8))
    assert policy.permits(IDENTITY, (0xD8, 0x000007)) is False
    assert policy.permits(IDENTITY, (0xD9, 0x000007)) is False


def test_foreign_identity_gets_nothing() -> None:
    foreign = decode_init(bytes.fromhex("EA413233414243444501"), is_can=True)
    policy = _policy((0xD9, 0xD8))
    assert policy.resolve(foreign) == frozenset()


@pytest.mark.parametrize(
    "grant",
    [
        (0xD9,),
        (0xD8, 0xD9, 0x000007, 0x000008, 0xB0),
        (0xD9, 0xD9),
        (0xD9, 0x1000000),
        (0xD9, True),
    ],
)
def test_invalid_grants_are_refused_at_construction(grant: tuple[int, ...]) -> None:
    with pytest.raises(SsmGroupPolicyError):
        SsmGroupReadPolicy(read_policy=scripted_policy(), grants=frozenset({grant}))


def test_grants_with_the_same_address_set_are_refused() -> None:
    with pytest.raises(SsmGroupPolicyError):
        SsmGroupReadPolicy(
            read_policy=scripted_policy(),
            grants=frozenset({(0xD9, 0xD8), (0xD8, 0xD9)}),
        )


def test_mutable_grant_container_is_refused() -> None:
    with pytest.raises(SsmGroupPolicyError):
        SsmGroupReadPolicy(
            read_policy=scripted_policy(),
            grants={(0xD9, 0xD8)},  # type: ignore[arg-type]
        )


def test_foreign_read_policy_is_refused() -> None:
    with pytest.raises(TypeError):
        SsmGroupReadPolicy(read_policy="policy")  # type: ignore[arg-type]


def test_validate_group_boundaries() -> None:
    assert validate_group([7, 8]) == (7, 8)
    for wrong in ([7], [7, 8, 9, 10, 11], [7, 7], ["7", 8], [7, -1]):
        with pytest.raises(SsmGroupPolicyError):
            validate_group(wrong)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_group_of_two_is_read() -> None:
    transport, wire = _transport(_policy((0xD9, 0xD8)), TWO_ADDRESS_EXCHANGE)
    await transport.initialize()
    result = await transport.read_group([0xD9, 0xD8])
    assert isinstance(result, GroupReadResult)
    assert result.ok is True
    assert result.values == b"\x03\x04"
    assert result.addresses == (0xD9, 0xD8)
    assert wire.writes.index("1008A8000000D900") < wire.writes.index("2100D80000000000")
    assert wire.writes[-1] == "ATCAF1"


@pytest.mark.asyncio
async def test_group_of_four_is_read() -> None:
    transport, _ = _transport(
        _policy((0xD9, 0xD8, 0x000007, 0x000008)), FOUR_ADDRESS_EXCHANGE
    )
    await transport.initialize()
    result = await transport.read_group([0xD9, 0xD8, 0x000007, 0x000008])
    assert result.ok is True
    assert result.values == b"\x03\x04\x05\x06"
    assert result.frames_sent == 3
    assert result.outcomes == ("flow_control", "silence", "answered")


@pytest.mark.asyncio
async def test_group_path_is_off_without_a_group_policy() -> None:
    transport, wire = _transport(None, TWO_ADDRESS_EXCHANGE)
    await transport.initialize()
    before = list(wire.writes)
    with pytest.raises(ElmCommandRejected):
        await transport.read_group([0xD9, 0xD8])
    assert wire.writes == before, "no byte may leave the adapter"


@pytest.mark.asyncio
async def test_group_needs_an_explicit_grant() -> None:
    transport, wire = _transport(_policy(), TWO_ADDRESS_EXCHANGE)
    await transport.initialize()
    before = list(wire.writes)
    with pytest.raises(ElmCommandRejected):
        await transport.read_group([0xD9, 0xD8])
    assert wire.writes == before


@pytest.mark.asyncio
async def test_ungranted_combination_of_permitted_addresses_is_refused() -> None:
    transport, wire = _transport(_policy((0xD9, 0xD8)), TWO_ADDRESS_EXCHANGE)
    await transport.initialize()
    before = list(wire.writes)
    with pytest.raises(ElmCommandRejected):
        await transport.read_group([0xD9, 0x000007])
    assert wire.writes == before


@pytest.mark.asyncio
async def test_group_before_initialize_is_refused() -> None:
    transport, wire = _transport(_policy((0xD9, 0xD8)), TWO_ADDRESS_EXCHANGE)
    with pytest.raises(ElmProtocolError):
        await transport.read_group([0xD9, 0xD8])
    assert wire.writes == []


@pytest.mark.asyncio
async def test_group_of_five_is_refused_before_any_io() -> None:
    transport, wire = _transport(_policy((0xD9, 0xD8)), TWO_ADDRESS_EXCHANGE)
    await transport.initialize()
    before = list(wire.writes)
    with pytest.raises(SsmGroupPolicyError):
        await transport.read_group([0xD9, 0xD8, 0x000007, 0x000008, 0xB0])
    assert wire.writes == before


@pytest.mark.asyncio
async def test_lost_answer_is_a_result_not_an_exception() -> None:
    transport, wire = _transport(
        _policy((0xD9, 0xD8)),
        {"1008A8000000D900": "30 00 00 00 00 00 00 00", "2100D80000000000": "NO DATA"},
    )
    await transport.initialize()
    result = await transport.read_group([0xD9, 0xD8])
    assert result.ok is False
    assert result.status is SegmentedStatus.NO_ANSWER
    assert result.values is None
    assert result.outcomes == ("flow_control", "no_data")
    assert wire.close_calls == 0, "a lost answer keeps the transport open"


@pytest.mark.asyncio
async def test_group_policy_of_another_session_is_refused() -> None:
    policy = _policy((0xD9, 0xD8))
    driver = ElmDriver(AdapterTransport(BASE), timeout=5.0)
    with pytest.raises(TypeError):
        SsmElmSession(driver, policy=scripted_policy(), group_policy=policy)


def test_a_failed_restore_is_visible_and_closes_the_session() -> None:
    """The adapter may keep the manual framing; then the door has to close."""
    transport, wire = _transport(
        _policy((0xD9, 0xD8)),
        {**TWO_ADDRESS_EXCHANGE, "ATST 32": "?"},
    )

    async def scenario() -> GroupReadResult:
        await transport.initialize()
        result = await transport.read_group([0xD9, 0xD8])
        with pytest.raises(ElmProtocolError):
            await transport.read_group([0xD9, 0xD8])
        return result

    result = asyncio.run(scenario())
    assert result.ok is True
    assert result.restored is False
    assert wire.close_calls == 1


def test_a_good_restore_is_reported() -> None:
    transport, wire = _transport(_policy((0xD9, 0xD8)), dict(TWO_ADDRESS_EXCHANGE))

    async def scenario() -> GroupReadResult:
        await transport.initialize()
        result = await transport.read_group([0xD9, 0xD8])
        await transport.close()
        return result

    result = asyncio.run(scenario())
    assert result.restored is True
    assert wire.close_calls == 1


def test_half_of_a_wide_parameter_is_not_a_grant() -> None:
    """The second byte of a wide value is permitted only together with the first."""
    from subaru_mcp.registry.model import (
        Capability,
        ParameterDefinition,
        ParameterRegistry,
        Priority,
        Protocol,
    )

    def definition(name: str, address: int, width: int) -> ParameterDefinition:
        return ParameterDefinition(
            id=name,
            name=name.upper(),
            description="synthetic",
            protocol=Protocol.SSM,
            address=address,
            byte_length=width,
            unit="count",
            conversion="identity",
            capability=Capability(8, 0),
            priority=Priority.NORMAL,
            target_hz=1.0,
            source="synthetic",
        )

    registry = ParameterRegistry(
        (definition("wide", 0x10, 2), definition("narrow", 0x20, 1))
    )
    read_policy = SsmReadPolicy(registry, IDENTITY.ssm_id, IDENTITY.rom_id)
    policy = SsmGroupReadPolicy(
        read_policy=read_policy,
        grants=frozenset({(0x10, 0x11), (0x11, 0x20)}),
    )
    # Both addresses of the second grant are permitted on their own; the grant is
    # still refused, because 0x11 is the second byte of a two-byte value.
    assert policy.permits(IDENTITY, (0x10, 0x11)) is True
    assert policy.resolve(IDENTITY) == frozenset({(0x10, 0x11)})
    assert policy.permits(IDENTITY, (0x11, 0x20)) is False
