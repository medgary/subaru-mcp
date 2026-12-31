"""One in-memory ECU invocation. No selectable transport or raw input."""

from subaru_mcp.simulator.ecu import VirtualEcu
from subaru_mcp.ssm.can import parse_can_response
from subaru_mcp.ssm.codec import decode_read, encode_read

from .model import GroupReadPlan, Value

MULTI = frozenset({"sequence", "padding", "partial_pad", "zero_pad", "extra_line"})
FAULTS = MULTI | {
    "",
    "opcode",
    "short",
    "long",
    "negative",
    "timeout",
    "eof",
    "no_data",
    "swap",
    "conversion",
    "disk",
}


def _caf(body: bytes, fault: str) -> bytes:
    if len(body) <= 7:
        return parse_can_response((body.hex(),))
    tail = body[6:]
    if fault == "zero_pad":
        tail = tail.ljust(7, b"\0")
    elif fault == "padding":
        tail = tail.ljust(7, b"\x01")
    elif fault == "partial_pad":
        tail += b"\0"
    label = "2" if fault == "sequence" else "1"
    lines = (f"{len(body):03X}", "0:" + body[:6].hex(), label + ":" + tail.hex())
    return parse_can_response(lines + ("2:00",) if fault == "extra_line" else lines)


def exchange(plan: GroupReadPlan, fault: str) -> tuple[Value, ...]:
    memory = {i: 0 if i == 12 else i for i in range(1, 20)}
    ecu = VirtualEcu(ssm_id=b"sim", rom_id=b"model", capabilities=b"", memory=memory)
    body = ecu.handle_request(encode_read(plan.addresses), is_can=True)
    if fault in ("timeout", "no_data", "eof"):
        raise TimeoutError if fault == "timeout" else EOFError
    if fault in ("opcode", "negative"):
        body = (b"\x7f" if fault == "negative" else b"\x00") + body[1:]
    elif fault == "short":
        body = body[:-1]
    elif fault == "long":
        body += b"\0"
    elif fault == "swap":
        body = body[:1] + body[2:3] + body[1:2] + body[3:]
    data = decode_read(_caf(body, fault), count=len(plan.addresses))
    values: list[Value] = []
    for key, positions in zip(plan.ids, plan.positions, strict=True):
        if fault == "conversion" and not values:
            values.append(Value(key, None, "error"))
        else:
            values.append(
                Value(
                    key,
                    int.from_bytes(bytes(data[i] for i in positions), "big"),
                    "good",
                )
            )
    return tuple(values)
