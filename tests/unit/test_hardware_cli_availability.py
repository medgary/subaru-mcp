"""Availability RED for the new Hardware QA CLI entry point."""

import importlib.util


def test_hardware_cli_entrypoint_is_available() -> None:
    assert importlib.util.find_spec("subaru_mcp.hardware.__main__") is not None
