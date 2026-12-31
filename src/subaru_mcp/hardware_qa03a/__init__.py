"""QA-03A: one manual segmented SSM2 group read over the adapter."""

__all__ = ["main"]


def main(argv: "list[str] | None" = None) -> int:
    from subaru_mcp.hardware_qa03a.cli import main as entry

    return entry(argv)
