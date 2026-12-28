"""Shared helpers for Sprint 08.2 trigger and failure visibility tests."""

import asyncio
import json
from collections.abc import Callable
from copy import deepcopy
from typing import Any

from sprint06_oracle import check_event, check_sample
from test_mcp_stdio import success

EXTENDED_STATUS_KEYS = frozenset({"active_tasks", "rule_status", "failure_category"})
VISIBILITY_KEYS = frozenset({"rule_status", "failure_category"})
LEGACY_STATUS_KEYS = frozenset(
    {
        "session_id",
        "protocol",
        "state",
        "revision",
        "pending",
        "committed_revision",
        "committed_polls",
        "archive_status",
    }
)


async def status_via_mcp(client: Any, tools: dict[str, Any]) -> dict[str, Any]:
    """Read get_status through MCP and validate it against tools/list."""
    return success(await client.call("get_status"), tools["get_status"])


async def wait_status(
    client: Any, tools: dict[str, Any], check: Any, *, timeout: float = 10.0
) -> dict[str, Any]:
    """Wait for an observed state with a deadline, without assuming a delay."""
    async with asyncio.timeout(timeout):
        while True:
            current = await status_via_mcp(client, tools)
            if check(current):
                return current
            await asyncio.sleep(0.005)


def error_text(reply: dict[str, Any]) -> str:
    result = reply["result"]
    assert result["isError"]
    assert "structuredContent" not in result
    return str(result["content"][0]["text"])


def assert_same_json(reply: dict[str, Any]) -> None:
    result = reply["result"]
    assert not result["isError"]
    text = result["content"][0]["text"]
    assert json.loads(text) == result["structuredContent"]


def assert_no_markers(reply: dict[str, Any], markers: tuple[str, ...]) -> None:
    text = json.dumps(reply, ensure_ascii=False)
    for marker in markers:
        assert marker not in text, f"private marker leaked: {marker}"


def assert_samples_match_archive(items: list[dict[str, Any]], polls: list[Any]) -> None:
    """The complete sample sequence is the archived sequence, without truncation."""
    assert len(items) == len(polls), "sample count differs from the archive"
    assert [
        (item["sequence"], item["parameter_id"], item["quality"]) for item in items
    ] == [
        (str(poll.record.sequence), poll.record.parameter_id, poll.quality.value)
        for poll in polls
    ]
    for item, poll in zip(items, polls, strict=True):
        # check_sample also compares the numeric type and exact value or failure kind.
        check_sample(item, poll)


def assert_events_match_archive(
    items: list[dict[str, Any]], events: list[Any], polls: list[Any]
) -> None:
    """Every event and its window context equals the archive, without truncation."""
    assert len(items) == len(events), "event count differs from the archive"
    assert [item["trigger_sequence"] for item in items] == [
        str(event.trigger.sequence) for event in events
    ]
    for item, event in zip(items, events, strict=True):
        # check_event also compares the archived window measurements and counts.
        check_event(item, event, polls)


def rewrite_success_payload(
    reply: dict[str, Any], mutate: Callable[[dict[str, Any]], None]
) -> dict[str, Any]:
    """Change a deep copy and keep text and structuredContent in sync."""
    changed = deepcopy(reply)
    result = changed["result"]
    data = result["structuredContent"]
    mutate(data)
    result["content"][0]["text"] = json.dumps(
        data, ensure_ascii=False, separators=(",", ":")
    )
    return changed
