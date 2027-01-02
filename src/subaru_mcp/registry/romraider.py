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
class RomRaiderComputed:
    """A parameter the file calculates from others: it has no address of its own."""

    id: str
    name: str
    description: str
    depends: tuple[str, ...]
    target: str | None
    source: str
    sha256: str


@dataclass(frozen=True)
class RomRaiderSwitch:
    """A flag: one bit of one byte, with no formula and no capability bit."""

    id: str
    name: str
    description: str
    address: int
    bit: int
    capability_byte_index: int
    target: str | None
    source: str
    sha256: str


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


@dataclass(frozen=True)
class RomRaiderDocument:
    """One SSM protocol, split by class so no class can be lost by accident."""

    parameters: tuple[RomRaiderParameter, ...]
    computed: tuple[RomRaiderComputed, ...]
    switches: tuple[RomRaiderSwitch, ...]
    ecuparam_count: int
    version: str | None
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
    return parse_romraider_document(xml, source=source).parameters


def parse_romraider_document(xml: bytes, *, source: str) -> RomRaiderDocument:
    """Parse the SSM protocol into every class the catalogue generator needs.

    `parse_romraider` stays as it was for callers that want only the readable
    parameters: the computed ones used to be swallowed there, and a computed
    parameter must be shown as unsupported rather than disappear.
    """
    if not isinstance(xml, bytes) or not 0 < len(xml) <= 16 * 1024 * 1024:
        raise RomRaiderParseError("Invalid XML input or size")
    if not isinstance(source, str) or not source.strip():
        raise RomRaiderParseError("Invalid source")
    root = _tree(xml)
    protocols = root.findall("protocols/protocol[@id='SSM']")
    if root.tag != "logger" or len(protocols) != 1:
        raise RomRaiderParseError("Expected one SSM protocol")
    protocol = protocols[0]
    containers = protocol.findall("parameters")
    if len(containers) != 1:
        raise RomRaiderParseError("Expected one parameters section")
    digest = hashlib.sha256(xml).hexdigest()
    result: list[RomRaiderParameter] = []
    seen: set[str] = set()
    computed: list[RomRaiderComputed] = []
    for node in containers[0].findall("parameter"):
        pid = _required(node, "id")
        if pid in seen:
            raise RomRaiderParseError("Duplicate parameter ID")
        seen.add(pid)
        addresses = node.findall("address")
        depends = node.find("depends") is not None
        if depends and not addresses:
            computed.append(_computed(node, pid, source, digest))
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
    return RomRaiderDocument(
        tuple(result),
        tuple(computed),
        _switches(protocol, source, digest),
        len(protocol.findall("ecuparams/ecuparam")),
        root.get("version"),
        source,
        digest,
    )


def _computed(node: Element, pid: str, source: str, digest: str) -> RomRaiderComputed:
    """Read a computed parameter without failing the readable ones.

    `parse_romraider` used to skip these silently, and its callers never looked
    inside. Naming them for the catalogue must not turn a readable file into an
    error, so a reference is accepted in both shapes the files use - an
    attribute `parameter="P8"` or the text `<ref>P8</ref>` - and a missing name
    or reference is simply carried as empty.
    """
    depends = node.find("depends")
    refs: list[str] = []
    if depends is not None:
        for ref in depends.findall("ref"):
            value = (ref.get("parameter") or ref.text or "").strip()
            if value:
                refs.append(value)
    return RomRaiderComputed(
        pid,
        node.get("name", ""),
        node.get("desc", ""),
        tuple(refs),
        node.get("target"),
        source,
        digest,
    )


def _switches(
    protocol: Element, source: str, digest: str
) -> tuple[RomRaiderSwitch, ...]:
    result: list[RomRaiderSwitch] = []
    seen: set[str] = set()
    nodes: list[Element] = []
    for container in protocol.findall("switches"):
        nodes.extend(container.findall("switch"))
    for node in nodes:
        sid = _required(node, "id")
        if sid in seen:
            raise RomRaiderParseError("Duplicate switch ID")
        seen.add(sid)
        result.append(
            RomRaiderSwitch(
                sid,
                _required(node, "name"),
                node.get("desc", ""),
                _number(_required(node, "byte").strip(), 0, 0xFFFFFF, base=16),
                _number(_required(node, "bit"), 0, 7),
                _number(_required(node, "ecubyteindex"), 8, 253),
                node.get("target"),
                source,
                digest,
            )
        )
    return tuple(result)
