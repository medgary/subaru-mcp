import pytest

from subaru_mcp.ssm.codec import SsmCodecError
from subaru_mcp.ssm.isotp import (
    FlowStatus,
    IsotpError,
    encode_frames,
    frame_hex,
    parse_flow_control,
    parse_frame_line,
    parse_single_frame,
    request_frames,
)


def test_group_of_two_matches_the_reference_exchange() -> None:
    frames = request_frames([0x000007, 0x000008])
    assert [frame_hex(frame) for frame in frames] == [
        "1008A80000000700",
        "2100080000000000",
    ]


def test_group_of_four_uses_one_more_continuation() -> None:
    frames = request_frames([0x000007, 0x000008, 0x000009, 0x00000A])
    assert [frame_hex(frame) for frame in frames] == [
        "100EA80000000700",
        "2100080000090000",
        "220A000000000000",
    ]


def test_group_of_three_pads_the_last_continuation() -> None:
    frames = request_frames([0x000007, 0x000008, 0x000009])
    assert [frame_hex(frame) for frame in frames] == [
        "100BA80000000700",
        "2100080000090000",
    ]


def test_every_frame_is_eight_bytes() -> None:
    assert all(len(frame) == 8 for frame in encode_frames(bytes(range(14))))


def test_single_frame_body_is_refused() -> None:
    with pytest.raises(IsotpError):
        encode_frames(b"\xa8\x00\x00\x00\x07")


def test_frame_hex_requires_one_frame() -> None:
    with pytest.raises(IsotpError):
        frame_hex(b"\x10\x08")


def test_flow_control_of_the_reference_car() -> None:
    flow = parse_flow_control(bytes.fromhex("3000000000000000"))
    assert flow.status is FlowStatus.CONTINUE
    assert flow.block_size == 0
    assert flow.separation_time == 0
    assert flow.separation_seconds == 0.0


def test_flow_control_wait_and_overflow() -> None:
    assert (
        parse_flow_control(bytes.fromhex("3100000000000000")).status is FlowStatus.WAIT
    )
    assert (
        parse_flow_control(bytes.fromhex("3200000000000000")).status
        is FlowStatus.OVERFLOW
    )


def test_flow_control_separation_timers() -> None:
    assert (
        parse_flow_control(bytes.fromhex("30000a0000000000")).separation_seconds == 0.01
    )
    assert (
        parse_flow_control(bytes.fromhex("3000f50000000000")).separation_seconds
        == 0.0005
    )
    assert (
        parse_flow_control(bytes.fromhex("3000900000000000")).separation_seconds == 0.0
    )


def test_flow_control_rejects_other_frames() -> None:
    with pytest.raises(IsotpError):
        parse_flow_control(bytes.fromhex("2100080000000000"))
    with pytest.raises(IsotpError):
        parse_flow_control(bytes.fromhex("3300000000000000"))


def test_single_frame_answer_is_stripped_of_padding() -> None:
    assert parse_single_frame(bytes.fromhex("03E8002F00000000")) == b"\xe8\x00\x2f"


def test_single_frame_rejects_non_zero_padding() -> None:
    with pytest.raises(IsotpError):
        parse_single_frame(bytes.fromhex("03E8002F00000001"))


def test_multi_frame_answer_is_unsupported() -> None:
    with pytest.raises(IsotpError):
        parse_single_frame(bytes.fromhex("100AE8002F000000"))


def test_frame_line_requires_exactly_one_frame() -> None:
    assert parse_frame_line("30 00 00 00 00 00 00 00") == bytes.fromhex(
        "3000000000000000"
    )
    with pytest.raises(IsotpError):
        parse_frame_line("30 00 00 00")
    with pytest.raises(IsotpError):
        parse_frame_line("ZZ 00 00 00 00 00 00 00")


def test_request_frames_follow_the_codec_limits() -> None:
    with pytest.raises(IsotpError):
        request_frames([0x000007])
    with pytest.raises(SsmCodecError):
        request_frames([0x1000000, 0x000008])
