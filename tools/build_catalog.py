"""Regenerate the catalogue module from the pinned RomRaider definition file.

Usage:
    python tools/build_catalog.py --source path/to/logger_METRIC_EN_v370.xml.gz
    python tools/build_catalog.py --source path/to/logger_METRIC_EN_v370.xml.gz --check

The `.gz` is unpacked in memory: the pinned hash belongs to the XML, because a
gzip header carries a timestamp and the same text would hash differently on
every download. `--check` renders the module and compares it with the committed
one without writing, so drift is a failure instead of a silent rewrite.
"""

from __future__ import annotations

import argparse
import gzip
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from subaru_mcp.catalog.generator import (
    GENERATED_MODULE,
    CatalogSourceError,
    build_catalog,
    render_module,
)


def _read(path: Path) -> bytes:
    data = path.read_bytes()
    if path.suffix.lower() == ".gz":
        return gzip.decompress(data)
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--output", type=Path, default=ROOT / GENERATED_MODULE)
    options = parser.parse_args(argv)
    try:
        catalog = build_catalog(_read(options.source), source_file=options.source.name)
    except (OSError, gzip.BadGzipFile, CatalogSourceError) as error:
        print(f"Cannot build the catalogue: {error}", file=sys.stderr)
        return 1
    text = render_module(catalog)
    counts = ", ".join(
        f"{reason}: {count}"
        for reason, count in sorted(catalog.reason_counts().items())
    )
    print(
        f"parameters {len(catalog.parameters)}, switches {len(catalog.switches)}, "
        f"excluded {len(catalog.excluded)} ({counts}), "
        f"ecuparams {catalog.ecuparam_count} not generated"
    )
    target = options.output
    if options.check:
        current = target.read_text(encoding="utf-8") if target.exists() else ""
        if current != text:
            print(f"{target} differs from the rendered module", file=sys.stderr)
            return 1
        print(f"{target} is up to date")
        return 0
    target.write_text(text, encoding="utf-8")
    print(f"wrote {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
