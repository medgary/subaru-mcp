"""Pure timing statistics for Hardware QA-02 report samples."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any


def _metric_values(
    samples: Sequence[Mapping[str, Any]], ended_elapsed_ms: float
) -> dict[str, float | int | None]:
    successful = [sample for sample in samples if sample.get("status") == "ok"]
    count = len(successful)
    if count == 0:
        return {
            "n": 0,
            "p50_ms": None,
            "p95_ms": None,
            "effective_hz": None,
            "max_gap_ms": None,
            "age_ms": None,
        }
    latencies = sorted(float(sample["elapsed_ms"]) for sample in successful)
    p50 = latencies[math.ceil(0.5 * count) - 1]
    p95 = latencies[math.ceil(0.95 * count) - 1]
    end_times = [float(sample["end_offset_ms"]) for sample in successful]
    if count > 1 and end_times[-1] > end_times[0]:
        effective_hz: float | None = (
            (count - 1) * 1000.0 / (end_times[-1] - end_times[0])
        )
    else:
        effective_hz = None
    max_gap: float | None = None
    if count > 1:
        max_gap = max(
            0.0,
            max(end_times[index] - end_times[index - 1] for index in range(1, count)),
        )
    age = max(0.0, ended_elapsed_ms - end_times[-1])
    return {
        "n": count,
        "p50_ms": p50,
        "p95_ms": p95,
        "effective_hz": effective_hz,
        "max_gap_ms": max_gap,
        "age_ms": age,
    }


def metrics_from_samples(
    samples: Sequence[Mapping[str, Any]], ended_elapsed_ms: float
) -> dict[str, float | int | None]:
    """Return n, nearest-rank percentiles, frequency, max gap and age."""
    return _metric_values(samples, ended_elapsed_ms)


def build_summary(
    samples: Sequence[Mapping[str, Any]],
    ids: Sequence[str],
    ended_elapsed_ms: float,
) -> dict[str, Any]:
    attempted = sum(1 for sample in samples if sample.get("status") in ("ok", "error"))
    succeeded = sum(1 for sample in samples if sample.get("status") == "ok")
    failed = sum(1 for sample in samples if sample.get("status") == "error")
    not_attempted = sum(
        1 for sample in samples if sample.get("status") == "not_attempted"
    )
    by_id = {
        identifier: metrics_from_samples(
            [sample for sample in samples if sample.get("id") == identifier],
            ended_elapsed_ms,
        )
        for identifier in ids
    }
    return {
        "planned": len(samples),
        "attempted": attempted,
        "succeeded": succeeded,
        "failed": failed,
        "not_attempted": not_attempted,
        "overall": metrics_from_samples(samples, ended_elapsed_ms),
        "by_id": by_id,
    }
