"""M20.4 documentation examples must stay valid against the published schema."""

import json
import re
from pathlib import Path

from jsonschema import Draft202012Validator

from subaru_mcp.mcp.models import ExtendedStatus

DOC = Path(__file__).resolve().parents[2] / "docs" / "specs" / "mcp-stdio.md"


def documented_status_examples() -> list[dict[str, object]]:
    text = DOC.read_text(encoding="utf-8")
    start = text.index("## Видимость правила и первичного сбоя")
    end = text.index("### Пустая страница событий", start)
    section = text[start:end]
    return [
        json.loads(match.group(1))
        for match in re.finditer(r"```json\n(\{.*?\})\n```", section, re.DOTALL)
        if match.group(1).startswith('{"session_id"')
    ]


def test_m20_4_documented_status_examples_match_published_schema():
    schema = ExtendedStatus.model_json_schema()
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    examples = documented_status_examples()
    states = {
        (item["state"], item["archive_status"], item["failure_category"])
        for item in examples
    }
    assert ("failed", "finalized", "collection") in states
    assert ("failed", "incomplete", "storage") in states
    assert any(
        item["state"] == "idle" and item["rule_status"] is None for item in examples
    )
    assert any(
        item["state"] == "running" and item["rule_status"] is not None
        for item in examples
    )
    for item in examples:
        assert validator.is_valid(item), item
        ExtendedStatus.model_validate(item)
