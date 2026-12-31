"""Reason codes and the shared CAF1 parser for the Sprint 10.2 group simulator.

Each refusal names one condition. A budget shortfall must not be reported as a
size or overlap problem, and the CAF1 reassembly lives in one public function.
"""

import importlib
from dataclasses import replace
from math import ceil

import pytest

from subaru_mcp.simulator.group import Denied, Grant, GroupSimulator
from subaru_mcp.ssm import can

TEN_ADDRESSES = tuple("ABCDEFGH")


def test_budget_shortfall_has_its_own_reason() -> None:
    """T-GR-23: остаток 5 при N=10 — это budget, а не размер и не пересечение."""
    sim = GroupSimulator(replace(Grant(), remaining=5))
    with pytest.raises(Denied, match="^budget$"):
        sim.prepare(TEN_ADDRESSES)
    assert sim.counters == (0, 0, 0, 0)
    assert sim.archive.records == ()


def test_single_address_is_not_a_group() -> None:
    """T-GR-40: N=1 отклоняется по своей причине."""
    with pytest.raises(Denied, match="^single address$"):
        GroupSimulator().prepare(("Z",))


def test_overlapping_addresses_have_their_own_reason() -> None:
    """T-GR-10: пересечение адресов отличается от превышения размера."""
    with pytest.raises(Denied, match="^overlap$"):
        GroupSimulator().prepare(("C", "alias"))


def test_unknown_id_differs_from_unadmitted() -> None:
    """T-GR-11/13: неизвестный ID и недопущенный ID — разные причины."""
    with pytest.raises(Denied, match="^unknown$"):
        GroupSimulator().prepare(("Q", "C"))
    with pytest.raises(Denied, match="^not admitted$"):
        GroupSimulator(Grant(allowed=("C", "D", "Z", "A"))).prepare(("C", "E"))


def test_size_limit_keeps_its_reason() -> None:
    """T-GR-40: 11 адресов остаются отказом по размеру."""
    with pytest.raises(Denied, match="^size$"):
        GroupSimulator().prepare(tuple("ABCDEFGK"))


def test_transport_and_capability_reasons_are_distinct() -> None:
    with pytest.raises(Denied, match="^transport$"):
        GroupSimulator(
            Grant(capability=type(Grant().capability)(multi_rx=False))
        ).prepare(tuple("CDEFGHI"))
    with pytest.raises(Denied, match="^capability or conditional scope$"):
        GroupSimulator().prepare(("P48", "C"))


def test_caf1_parser_is_public() -> None:
    """Разбор CAF1 — один публичный путь, приватного дубля больше нет."""
    assert callable(can.parse_can_response)
    assert not hasattr(can, "_parse_response")
    assert can.parse_can_response(("E8 01 02",)) == b"\xe8\x01\x02"
    frames = ("008", "0:E8 01 02 03 04 05", "1:06 07")
    assert can.parse_can_response(frames) == bytes.fromhex("E801020304050607")


def test_group_exchange_uses_the_public_parser(monkeypatch) -> None:
    """Обмен симулятора идёт через тот же разбор CAF1, а не через копию."""
    module = importlib.import_module("subaru_mcp.simulator.group.exchange")
    seen: list[tuple[str, ...]] = []
    real = module.parse_can_response

    def wrapper(lines: tuple[str, ...]) -> bytes:
        seen.append(lines)
        return real(lines)

    monkeypatch.setattr(module, "parse_can_response", wrapper)
    sim = GroupSimulator()
    result = sim.send(sim.prepare(("C", "D")))
    assert result.error is None
    assert seen


@pytest.mark.parametrize(
    "names,hz",
    [
        ("CD", 1.0),
        ("A", 1.0),
        ("AZ", 1.0),
        ("CDEFGH", 0.2),
        ("ABCDEFGH", 0.2),
        ("ABCDEFGH", 0.1),
    ],
)
def test_schedule_is_stricter_than_d05(names: str, hz: float) -> None:
    """Шаг стартов задан контрактом и не быстрее предела D-05 §8.2."""
    sim = GroupSimulator(Grant(hz=hz))
    plan = sim.prepare(tuple(names))
    sim.send(plan)
    assert sim.next_ms == max(500 * len(plan.addresses), ceil(1000 / hz))
    assert sim.next_ms >= (250 if len(plan.ids) <= 4 else 500)


def test_sanctioned_cadence_is_unreachable() -> None:
    """Каденцию 250 мс симулятор не воспроизводит: она проверяется только на реальном пути."""
    sim = GroupSimulator(Grant(hz=1.0))
    sim.send(sim.prepare(tuple("CD")))
    assert sim.next_ms > 250
