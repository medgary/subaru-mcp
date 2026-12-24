import subprocess
import sys


def test_module_help():
    result = subprocess.run(
        [sys.executable, "-m", "subaru_mcp.simulator", "--help"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0
    assert "--scenario" in result.stdout
