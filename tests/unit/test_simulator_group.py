import pytest

from subaru_mcp.simulator.ecu import VirtualEcu
from subaru_mcp.simulator.elm import GROUP_FAULTS, VirtualElm


def _ecu() -> VirtualEcu:
    return VirtualEcu(
        ssm_id=b"123",
        rom_id=b"ABCDE",
        capabilities=b"\x01",
        memory={0x000007: 0x00, 0x000008: 0x30, 0x000009: 0x80, 0x00000A: 0x7E},
    )


def _configured(**kwargs: object) -> VirtualElm:
    elm = VirtualElm(_ecu(), **kwargs)  # type: ignore[arg-type]
    for command in ("ATSP6", "ATCAF1", "ATH0", "ATSH7E0", "ATCRA7E8"):
        assert elm.exchange(command).endswith(b"OK\r>")
    return elm


def _lines(elm: VirtualElm, command: str) -> list[str]:
    return [
        line
        for line in elm.exchange(command)
        .decode("ascii")
        .replace("\r", "\n")
        .split("\n")
        if line.strip() and line.strip() not in {"OK", ">", command}
    ]


def test_eight_byte_body_is_refused_in_caf1() -> None:
    elm = _configured()
    assert _lines(elm, "A800000007000008") == ["?"]


def test_seven_byte_body_still_works_in_caf1() -> None:
    elm = _configured()
    assert _lines(elm, "A800000007") == ["E8 00"]


def test_manual_group_of_two() -> None:
    elm = _configured()
    assert elm.exchange("ATCAF0").endswith(b"OK\r>")
    assert _lines(elm, "1008A80000000700") == ["30 00 00 00 00 00 00 00"]
    assert _lines(elm, "2100080000000000") == ["03 E8 00 30 00 00 00 00"]


def test_manual_group_of_four_answers_after_the_last_frame() -> None:
    elm = _configured()
    elm.exchange("ATCAF0")
    assert _lines(elm, "100EA80000000700") == ["30 00 00 00 00 00 00 00"]
    assert _lines(elm, "2100080000090000") == []
    assert _lines(elm, "220A000000000000") == ["05 E8 00 30 80 7E 00 00"]


def test_values_follow_the_request_order() -> None:
    elm = _configured()
    elm.exchange("ATCAF0")
    _lines(elm, "1008A80000000800")
    assert _lines(elm, "2100070000000000") == ["03 E8 30 00 00 00 00 00"]


def test_flow_control_wait_is_simulated() -> None:
    elm = _configured(group_fault="flow_wait")
    elm.exchange("ATCAF0")
    assert _lines(elm, "1008A80000000700") == ["31 00 00 00 00 00 00 00"]


def test_flow_control_overflow_is_simulated() -> None:
    elm = _configured(group_fault="flow_overflow")
    elm.exchange("ATCAF0")
    assert _lines(elm, "1008A80000000700") == ["32 00 00 00 00 00 00 00"]


def test_missing_answer_on_the_last_frame() -> None:
    elm = _configured(group_fault="no_data_last")
    elm.exchange("ATCAF0")
    _lines(elm, "1008A80000000700")
    assert _lines(elm, "2100080000000000") == ["NO DATA"]


def test_rejected_last_frame() -> None:
    elm = _configured(group_fault="reject_last")
    elm.exchange("ATCAF0")
    _lines(elm, "1008A80000000700")
    assert _lines(elm, "2100080000000000") == ["?"]


def test_silence_between_continuations_can_be_no_data() -> None:
    elm = _configured(group_fault="no_data_between")
    elm.exchange("ATCAF0")
    _lines(elm, "100EA80000000700")
    assert _lines(elm, "2100080000090000") == ["NO DATA"]
    assert _lines(elm, "220A000000000000") == ["05 E8 00 30 80 7E 00 00"]


def test_frame_with_wrong_length_is_refused() -> None:
    elm = _configured()
    elm.exchange("ATCAF0")
    assert _lines(elm, "1008A8000000") == ["?"]


def test_continuation_without_a_first_frame_is_refused() -> None:
    elm = _configured()
    elm.exchange("ATCAF0")
    assert _lines(elm, "2100080000000000") == ["?"]


def test_return_to_caf1_restores_the_seven_byte_limit() -> None:
    elm = _configured()
    elm.exchange("ATCAF0")
    elm.exchange("ATCAF1")
    assert _lines(elm, "A800000007000008") == ["?"]


def test_unknown_address_in_a_group_is_no_data() -> None:
    elm = _configured()
    elm.exchange("ATCAF0")
    _lines(elm, "1008A8000000D900")
    assert _lines(elm, "2100D80000000000") == ["NO DATA"]


def test_invalid_fault_is_refused() -> None:
    with pytest.raises(ValueError):
        VirtualElm(_ecu(), group_fault="explode")


def test_faults_are_a_closed_set() -> None:
    assert "flow_wait" in GROUP_FAULTS
    assert "silence" not in GROUP_FAULTS
