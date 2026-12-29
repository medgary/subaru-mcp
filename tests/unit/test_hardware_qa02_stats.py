"""Q2-11: pure statistics for Hardware QA-02."""

from __future__ import annotations

from typing import Any

import pytest

from subaru_mcp.hardware_qa02.stats import build_summary, metrics_from_samples


def sample(
    seq: int,
    identifier: str,
    *,
    status: str = "ok",
    elapsed_ms: float | None = 10.0,
    end_offset_ms: float | None = None,
) -> dict[str, Any]:
    return {
        "seq": seq,
        "id": identifier,
        "status": status,
        "elapsed_ms": elapsed_ms,
        "end_offset_ms": (float(seq * 100) if end_offset_ms is None else end_offset_ms),
    }


def test_nearest_rank_percentiles_and_frequency() -> None:
    samples = [
        sample(1, "p70", elapsed_ms=1.0, end_offset_ms=100.0),
        sample(2, "p70", elapsed_ms=2.0, end_offset_ms=350.0),
        sample(3, "p70", elapsed_ms=3.0, end_offset_ms=600.0),
        sample(4, "p70", elapsed_ms=4.0, end_offset_ms=600.0),
        sample(5, "p70", elapsed_ms=50.0, end_offset_ms=850.0),
    ]
    metrics = metrics_from_samples(samples, ended_elapsed_ms=900.0)
    assert metrics == {
        "n": 5,
        "p50_ms": 3.0,
        "p95_ms": 50.0,
        "effective_hz": pytest.approx(5.333333333333333),
        "max_gap_ms": 250.0,
        "age_ms": 50.0,
    }


def test_percentiles_match_nearest_rank_for_sample_counts() -> None:
    samples = [
        sample(1, "p70", elapsed_ms=5.0, end_offset_ms=10.0),
        sample(2, "p70", elapsed_ms=1.0, end_offset_ms=20.0),
    ]
    assert metrics_from_samples(samples, ended_elapsed_ms=20.0)["p50_ms"] == 1.0
    assert metrics_from_samples(samples, ended_elapsed_ms=20.0)["p95_ms"] == 5.0
    one = metrics_from_samples([samples[0]], ended_elapsed_ms=15.0)
    assert one == {
        "n": 1,
        "p50_ms": 5.0,
        "p95_ms": 5.0,
        "effective_hz": None,
        "max_gap_ms": None,
        "age_ms": 5.0,
    }
    empty = metrics_from_samples([], ended_elapsed_ms=15.0)
    assert empty == {
        "n": 0,
        "p50_ms": None,
        "p95_ms": None,
        "effective_hz": None,
        "max_gap_ms": None,
        "age_ms": None,
    }


def test_zero_frequency_denominator_is_null_and_gap_is_zero() -> None:
    samples = [
        sample(1, "p70", elapsed_ms=3.0, end_offset_ms=100.0),
        sample(2, "p70", elapsed_ms=4.0, end_offset_ms=100.0),
    ]
    metrics = metrics_from_samples(samples, ended_elapsed_ms=200.0)
    assert metrics["effective_hz"] is None
    assert metrics["max_gap_ms"] == 0.0
    assert metrics["age_ms"] == 100.0


def test_failed_and_not_attempted_samples_are_excluded() -> None:
    samples = [
        sample(1, "p70", status="ok", elapsed_ms=3.0, end_offset_ms=100.0),
        sample(2, "p70", status="error", elapsed_ms=999.0, end_offset_ms=200.0),
        sample(3, "p70", status="not_attempted", elapsed_ms=None, end_offset_ms=None),
    ]
    metrics = metrics_from_samples(samples, ended_elapsed_ms=250.0)
    assert metrics["n"] == 1
    assert metrics["p50_ms"] == 3.0
    assert metrics["age_ms"] == 150.0


def test_build_summary_counts_groups_and_preserves_id_order() -> None:
    samples = [
        sample(1, "p70", end_offset_ms=100.0, elapsed_ms=10.0),
        sample(2, "p63", end_offset_ms=200.0, elapsed_ms=20.0),
        sample(3, "p70", status="error", end_offset_ms=300.0, elapsed_ms=30.0),
        sample(4, "p70", status="not_attempted", elapsed_ms=None, end_offset_ms=None),
    ]
    summary = build_summary(samples, ("p70", "p63", "p64"), 400.0)
    assert summary["planned"] == 4
    assert summary["attempted"] == 3
    assert summary["succeeded"] == 2
    assert summary["failed"] == 1
    assert summary["not_attempted"] == 1
    assert list(summary["by_id"]) == ["p70", "p63", "p64"]
    assert summary["by_id"]["p70"]["n"] == 1
    assert summary["by_id"]["p63"]["n"] == 1
    assert summary["by_id"]["p64"]["n"] == 0
    assert summary["overall"]["n"] == 2


def test_summary_ignores_utc_representation_and_uses_monotonic_offsets() -> None:
    samples = [
        sample(1, "p70", end_offset_ms=100.0),
        sample(2, "p70", end_offset_ms=600.0),
    ]
    metrics = metrics_from_samples(samples, ended_elapsed_ms=700.0)
    assert metrics["n"] == 2
    assert metrics["effective_hz"] == pytest.approx(2.0)
    assert metrics["max_gap_ms"] == 500.0
    assert metrics["age_ms"] == 100.0


def test_three_completions_give_four_hertz_and_250_ms_gap() -> None:
    samples = [
        sample(1, "p70", elapsed_ms=10.0, end_offset_ms=100.0),
        sample(2, "p70", elapsed_ms=20.0, end_offset_ms=350.0),
        sample(3, "p70", elapsed_ms=30.0, end_offset_ms=600.0),
    ]
    metrics = metrics_from_samples(samples, ended_elapsed_ms=700.0)
    assert metrics["n"] == 3
    assert metrics["effective_hz"] == pytest.approx(4.0)
    assert metrics["max_gap_ms"] == 250.0
    assert metrics["age_ms"] == 100.0


def test_utc_jump_does_not_affect_monotonic_statistics() -> None:
    first = sample(1, "p70", elapsed_ms=5.0, end_offset_ms=100.0)
    second = sample(2, "p70", elapsed_ms=7.0, end_offset_ms=600.0)
    first["measured_utc"] = "2026-01-01T00:00:10.000000Z"
    second["measured_utc"] = "2025-01-01T00:00:10.000000Z"
    metrics = metrics_from_samples([first, second], ended_elapsed_ms=700.0)
    assert metrics["n"] == 2
    assert metrics["effective_hz"] == pytest.approx(2.0)
    assert metrics["max_gap_ms"] == 500.0
    assert metrics["age_ms"] == 100.0
