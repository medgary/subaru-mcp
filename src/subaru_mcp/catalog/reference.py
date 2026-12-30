"""Pinned, explicit import. Only the index permits release of its curated labels."""

import gzip
import hashlib
from collections import Counter
from dataclasses import replace
from pathlib import Path
from typing import Any

from subaru_mcp.hardware_qa02.catalog import TRUSTED_BY_ID
from subaru_mcp.registry.mapping import map_romraider
from subaru_mcp.registry.model import Capability
from subaru_mcp.registry.romraider import RomRaiderParameter, parse_romraider

from .model import (
    INDEX_PATH,
    REVISION,
    XML_DIGEST,
    XML_HASH,
    XML_PATH,
    Catalog,
    Entry,
    _publish,
    digest,
    invalid,
    obd_entries,
    standard,
    strict,
)

INDEX = "43b9637f4ffa63a42f53cfb7f2b3ad666232b5c7a3c6983d58612c28ef091e58"
SELECTION = "0874b63b189b5c99e2a03f3d22b2b917be3e1d9c58fcda50af5a4aeec49d4185"
SECTIONS = (
    ("parameters", "params", 58),
    ("switches", "switches", 40),
    ("extended", "ecuparams", 55),
)


def _read(path: Path, expected: str) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(16 * 1024 * 1024 + 1)
    if len(data) > 16 * 1024 * 1024 or hashlib.sha256(data).hexdigest() != expected:
        invalid()
    return data


def _selected(
    selection: dict[str, Any], index: dict[str, Any]
) -> dict[str, dict[str, Any]]:
    if (
        set(selection)
        != {"schema", "source_sha256", "parameters", "switches", "extended"}
        or selection["schema"] != "subaru-selection/1"
        or selection["source_sha256"] != INDEX.upper()
    ):
        invalid()
    records: dict[str, dict[str, Any]] = {}
    for name, section, size in SECTIONS:
        ids = selection[name]
        if (
            not isinstance(ids, list)
            or len(ids) != size
            or any(type(k) is not str or k.upper() != k for k in ids)
        ):
            invalid()
        selected = set(ids)
        if len(selected) != size or selected.intersection(records):
            invalid()
        rows = [p for p in index[section] if p["id"] in selected]
        if len(rows) != size or {p["id"] for p in rows} != selected:
            invalid()
        records.update({p["id"]: p for p in rows})
    return records


def _slots(e: Entry) -> tuple[tuple[int, int], ...]:
    if e.kind != "parameter" or e.address is None:
        return ()
    return tuple((e.target, e.address + i) for i in range(e.width))


def _resolve_overlaps(entries: list[Entry]) -> list[Entry]:
    """Switch bits can share a byte. Standard scalar ranges cannot overlap."""
    counts = Counter(slot for e in entries for slot in _slots(e))
    return [
        replace(
            e,
            ambiguous=True,
            unit=None,
            conversion="unavailable",
            formula="unsupported",
        )
        if any(counts[slot] > 1 for slot in _slots(e))
        else e
        for e in entries
    ]


def _check_avcs(d: RomRaiderParameter, item: Entry) -> None:
    key, en = item.key, item.en
    conv = d.conversions[0]
    angle = item.conversion == "angle"
    side = "Right" if key in ("p48", "p50") else "Left"
    name = ("Intake VVT Advance Angle " if angle else "Intake OCV Duty ") + side
    if (
        d.name != name
        or en != name
        or conv.units != ("degrees" if angle else "%")
        or conv.expression != ("x-50" if item.conversion == "angle" else "x*100/255")
        or conv.has_replacements
        or conv.storage_type is not None
        or conv.endian is not None
        or item.ambiguous
    ):
        invalid()


def _parameter(d: RomRaiderParameter, row: dict[str, Any]) -> Entry:
    source = d.id
    key = source.lower()
    en, ru, target = row["n"], row["ru"], row["t"]
    address, width, bit = row["a"]
    if (
        d.target != str(target)
        or d.capability != Capability(row["b"], row["cb"])
        or row["dep"]
        or len(d.addresses) != 1
        or bit != -1
        or d.addresses[0].bit is not None
        or (address, width) != (d.addresses[0].address, d.addresses[0].length)
    ):
        invalid()
    ambiguous = len(d.conversions) != 1
    if key in TRUSTED_BY_ID:
        approved = TRUSTED_BY_ID[key]
        matched = map_romraider([d], selections=[(source, approved.unit)]).get(key)
        if matched.conversion != approved.conversion:
            invalid()
        ambiguous = False
    item = standard(
        key,
        en,
        ru,
        d.capability,
        address,
        width,
        target,
        REVISION,
        INDEX,
        ambiguous=ambiguous,
    )
    if item.formula == "candidate":
        _check_avcs(d, item)
    return item


def _build(base: Path, path: Path) -> Catalog:
    selected = strict(_read(path, SELECTION))
    rows = _selected(
        selected,
        strict(
            _read(base / INDEX_PATH, INDEX),
            16 * 1024 * 1024,
        ),
    )
    xml = gzip.decompress(_read(base / XML_PATH, XML_HASH))
    if hashlib.sha256(xml).hexdigest() != XML_DIGEST:
        invalid()
    definitions = {d.id: d for d in parse_romraider(xml, source="v370")}
    entries = obd_entries()
    for source, row in rows.items():
        key = source.lower()
        en, ru, target = row["n"], row["ru"], row["t"]
        if not en.strip() or not ru.strip():
            invalid()
        if source in selected["parameters"]:
            entries.append(_parameter(definitions[source], row))
        elif source in selected["switches"]:
            entries.append(
                Entry(
                    key,
                    en,
                    ru,
                    "switches",
                    ("переключатель", "switch"),
                    "switch",
                    source,
                    REVISION,
                    INDEX,
                    Capability(row["b"], row["bit"]),
                    row["a"],
                    1,
                    target,
                    bit=row["bit"],
                )
            )
        else:
            entries.append(
                Entry(
                    key,
                    en,
                    ru,
                    "extended",
                    ("rom", "калибровка"),
                    "extended",
                    source,
                    REVISION,
                    INDEX,
                    target=target,
                    ambiguous=len(row["r"]) != 1,
                    rom_keys=tuple(sorted(digest(variant) for variant in row["r"])),
                )
            )
    result = _publish(_resolve_overlaps(entries))
    if len(entries) != 165 or {e.source_id for e in entries if e.kind != "obd"} != set(
        rows
    ):
        invalid()
    return result


def build_reference(base: Path, selection: Path) -> Catalog:
    try:
        return _build(base, selection)
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError):
        raise ValueError("invalid_reference") from None
