"""A user interrupt while rendering help must not expose a traceback."""

import pytest
from hardware_cli_helpers import run_python_code


@pytest.mark.asyncio
async def test_help_interrupt_is_safe() -> None:
    result = await run_python_code(
        """
import runpy
from unittest.mock import Mock
from subaru_mcp.hardware import cli
cli.render_help = Mock(side_effect=KeyboardInterrupt)
cli.TcpTransport = Mock(side_effect=AssertionError)
runpy.run_module("subaru_mcp.hardware", run_name="__main__")
""",
        ["--help"],
    )
    assert result.returncode == 130
    assert result.stdout == ""
    assert result.stderr == "Hardware QA interrupted.\n"
