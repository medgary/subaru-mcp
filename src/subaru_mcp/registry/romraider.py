"""Read-only intermediate RomRaider definitions."""

import hashlib
import re
from dataclasses import dataclass
from xml.etree.ElementTree import Element, TreeBuilder
from xml.parsers import expat

from subaru_mcp.registry.model import Capability


class RomRaiderParseError(ValueError):
    """Invalid or unsupported XML definition."""


@dataclass(frozen=True)
class RomRaiderAddress:
    address: int
    length: int
    bit: int | None


@dataclass(frozen=True)
class RomRaiderConversion:
    units: str
    expression: str
    storage_type: str | None
    endian: str | None
    has_replacements: bool


@dataclass(frozen=True)
class RomRaiderParameter:
    id: str
    name: str
    description: str
    addresses: tuple[RomRaiderAddress, ...]
    capability: Capability
    conversions: tuple[RomRaiderConversion, ...]
    target: str | None
    source: str
    sha256: str


def _reject(*args: object) -> None:
    raise RomRaiderParseError("Forbidden XML construct")


def _tree(xml: bytes) -> Element:
    builder = TreeBuilder()
    parser = expat.ParserCreate(namespace_separator="}")
    parser.specified_attributes = True
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    depth = count = 0

    def start(name: str, attrs: dict[str, str]) -> None:
        nonlocal depth, count
        depth += 1
        count += 1
        if (
            depth > 64
            or count > 500_000
            or name.startswith("http://www.w3.org/2001/XInclude}")
        ):
            _reject()
        builder.start(name, attrs)

    def end(name: str) -> None:
        nonlocal depth
        builder.end(name)
        depth -= 1

    def doctype(
        name: str, system: str | None, public: str | None, internal: int
    ) -> None:
        if name != "logger" or system not in (None, "logger.dtd") or public is not None:
            _reject()

    def declaration(version: str, encoding: str | None, standalone: int) -> None:
        if encoding is not None and encoding.lower() != "utf-8":
            _reject()

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = builder.data
    parser.StartDoctypeDeclHandler = doctype
    parser.XmlDeclHandler = declaration
    parser.EntityDeclHandler = _reject
    parser.ExternalEntityRefHandler = _reject  # type: ignore[assignment]
    parser.SkippedEntityHandler = _reject
    try:
        xml.decode("utf-8-sig")
        if b"\x00" in xml:
            _reject()
        parser.Parse(xml, True)
    except (UnicodeError, expat.ExpatError) as exc:
        raise RomRaiderParseError("Invalid XML") from exc
    return builder.close()


def _required(node: Element, key: str) -> str:
    value = node.get(key, "")
    if not value.strip():
        raise RomRaiderParseError(f"Missing {key}")
    return value


def _number(value: str, low: int, high: int, *, base: int = 10) -> int:
    pattern = r"0[xX][0-9a-fA-F]+" if base == 16 else r"[0-9]+"
    if not re.fullmatch(pattern, value):
        raise RomRaiderParseError("Invalid numeric field")
    try:
        result = int(value, base)
    except ValueError as exc:
        raise RomRaiderParseError("Invalid numeric field") from exc
    if not low <= result <= high:
        raise RomRaiderParseError("Numeric field out of range")
    return result


def _address(node: Element) -> RomRaiderAddress:
    if len(node):
        raise RomRaiderParseError("Nested address")
    address = _number((node.text or "").strip(), 0, 0xFFFFFF, base=16)
    length = _number(node.get("length", "1"), 1, 0x1000000 - address)
    bit = node.get("bit")
    return RomRaiderAddress(
        address, length, None if bit is None else _number(bit, 0, 7)
    )


def _conversion(node: Element) -> RomRaiderConversion:
    return RomRaiderConversion(
        _required(node, "units"),
        _required(node, "expr"),
        node.get("storagetype"),
        node.get("endian"),
        node.find("replacements") is not None or node.find("replacement") is not None,
    )


def parse_romraider(xml: bytes, *, source: str) -> tuple[RomRaiderParameter, ...]:
    """Parse local XML without evaluating expressions or accessing resources."""
    if not isinstance(xml, bytes) or not 0 < len(xml) <= 16 * 1024 * 1024:
        raise RomRaiderParseError("Invalid XML input or size")
    if not isinstance(source, str) or not source.strip():
        raise RomRaiderParseError("Invalid source")
    root = _tree(xml)
    protocols = root.findall("protocols/protocol[@id='SSM']")
    if root.tag != "logger" or len(protocols) != 1:
        raise RomRaiderParseError("Expected one SSM protocol")
    containers = protocols[0].findall("parameters")
    if len(containers) != 1:
        raise RomRaiderParseError("Expected one parameters section")
    digest = hashlib.sha256(xml).hexdigest()
    result: list[RomRaiderParameter] = []
    seen: set[str] = set()
    for node in containers[0].findall("parameter"):
        pid = _required(node, "id")
        if pid in seen:
            raise RomRaiderParseError("Duplicate parameter ID")
        seen.add(pid)
        addresses = node.findall("address")
        depends = node.find("depends") is not None
        if depends and not addresses:
            continue
        if depends or not addresses:
            raise RomRaiderParseError("Invalid address/dependency combination")
        conversions = tuple(
            _conversion(c) for c in node.findall("conversions/conversion")
        )
        if not conversions:
            raise RomRaiderParseError("Missing conversions")
        result.append(
            RomRaiderParameter(
                pid,
                _required(node, "name"),
                node.get("desc", ""),
                tuple(_address(a) for a in addresses),
                Capability(
                    _number(_required(node, "ecubyteindex"), 8, 253),
                    _number(_required(node, "ecubit"), 0, 7),
                ),
                conversions,
                node.get("target"),
                source,
                digest,
            )
        )
    return tuple(result)
