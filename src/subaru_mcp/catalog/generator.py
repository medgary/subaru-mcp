"""Turn the pinned RomRaider file into the generated catalogue module.

The generator is the only place that reads the definition file, and it reads it
through `parse_romraider_document` - the existing Expat parser with its size
limit, entity refusal and duplicate checks. Expressions are compiled by
`compile_affine` into exact rationals; nothing here evaluates RomRaider text at
runtime, and nothing here decides what may be read from a car. The capability
bit still does that, at read time.

A definition is either a catalogue entry or a named exclusion. There is no
third outcome: a parameter the generator does not understand stops the build
instead of disappearing.
"""

import hashlib
import re
from dataclasses import dataclass

from subaru_mcp.catalog.generated_model import (
    ExcludedParameter,
    ExclusionReason,
    GeneratedCatalog,
    GeneratedConversion,
    GeneratedParameter,
    GeneratedSwitch,
)
from subaru_mcp.registry.affine import AffineExpressionError, compile_affine
from subaru_mcp.registry.model import ENGINE_TARGETS
from subaru_mcp.registry.romraider import (
    RomRaiderConversion,
    RomRaiderParameter,
    RomRaiderSwitch,
    parse_romraider_document,
)

# The file is pinned by ADR-0006: the hash is of the unpacked XML, because gzip
# headers carry a timestamp and would make the same text hash differently.
PINNED_SOURCE_FILE = "logger_METRIC_EN_v370.xml.gz"
PINNED_SHA256 = "e5fa42e381eae904437f87319bd891cc497340d1c4758dde6f652f8eeeccc68f"
PINNED_SIZE = 2_288_834
GENERATED_MODULE = "src/subaru_mcp/catalog/generated.py"

MAX_WIDTH = 2
# The formatter's own limit: a wrapped affine pair is laid out the way it does.
MAX_LINE = 88

_IDENTIFIER = re.compile(r"[a-z][a-z0-9_]*")


class CatalogSourceError(ValueError):
    """Not the pinned file, or a definition the generator cannot turn into an entry."""


@dataclass(frozen=True)
class _Accepted:
    value: GeneratedParameter


@dataclass(frozen=True)
class _Rejected:
    value: ExcludedParameter


def build_catalog(
    xml: bytes,
    *,
    source_file: str = PINNED_SOURCE_FILE,
    expected_sha256: str = PINNED_SHA256,
    expected_size: int = PINNED_SIZE,
) -> GeneratedCatalog:
    """Build the catalogue from the pinned file, or refuse the file.

    The hash and the size are arguments so that a small fixture can go through
    the same classification in tests. The shipped path never passes them: the
    default is the pinned file, and a different one is refused.
    """
    _verify_source(xml, expected_sha256, expected_size)
    document = parse_romraider_document(xml, source=source_file)
    parameters: list[GeneratedParameter] = []
    switches: list[GeneratedSwitch] = []
    excluded: list[ExcludedParameter] = []
    taken: set[str] = set()
    for parameter in document.parameters:
        outcome = _classify(parameter, taken)
        if isinstance(outcome, _Accepted):
            taken.add(outcome.value.id)
            parameters.append(outcome.value)
        else:
            excluded.append(outcome.value)
    for switch in document.switches:
        outcome = _classify_switch(switch)
        if isinstance(outcome, _Accepted):
            switches.append(outcome.value)
        else:
            excluded.append(outcome.value)
    for computed in document.computed:
        excluded.append(
            ExcludedParameter(
                computed.id,
                computed.name,
                ExclusionReason.COMPUTED,
                "no address, " + str(len(computed.depends)) + " dependencies",
            )
        )
    parameters.sort(key=lambda item: item.source_id)
    switches.sort(key=lambda item: item.source_id)
    excluded.sort(key=lambda item: item.source_id)
    return GeneratedCatalog(
        tuple(parameters),
        tuple(switches),
        tuple(excluded),
        document.ecuparam_count,
        source_file,
        document.sha256,
        document.version or "",
    )


def _verify_source(xml: bytes, expected_sha256: str, expected_size: int) -> None:
    if not isinstance(xml, bytes) or len(xml) != expected_size:
        raise CatalogSourceError("Source size does not match the pinned file")
    digest = hashlib.sha256(xml).hexdigest()
    if digest != expected_sha256:
        raise CatalogSourceError(f"Source sha256 is {digest}, not the pinned one")


def _classify(parameter: RomRaiderParameter, taken: set[str]) -> _Accepted | _Rejected:
    reference = parameter.id
    name = parameter.name

    def reject(reason: ExclusionReason, detail: str = "") -> _Rejected:
        return _Rejected(ExcludedParameter(reference, name, reason, detail))

    target = _target(parameter)
    if target is None:
        return reject(ExclusionReason.UNKNOWN_TARGET, parameter.target or "")
    addresses = parameter.addresses
    if any(address.bit is not None for address in addresses):
        return reject(ExclusionReason.BIT_IN_ADDRESS)
    # The shape of the value is checked before the module, so that a parameter
    # wrong in two ways keeps the more specific reason: P148 is both a TCU
    # parameter and a value stitched from two non-adjacent bytes.
    if len(addresses) > 1:
        joined = ", ".join(f"0x{address.address:06X}" for address in addresses)
        return reject(
            ExclusionReason.NON_ADJACENT_ADDRESSES, f"{joined}, target={target}"
        )
    if target not in ENGINE_TARGETS:
        return reject(ExclusionReason.TCU_MODULE, f"target={target}")
    width = addresses[0].length
    if width not in (1, MAX_WIDTH):
        return reject(ExclusionReason.UNSUPPORTED_WIDTH, f"{width} bytes")
    conversions: list[GeneratedConversion] = []
    for conversion in parameter.conversions:
        rejected = _check_conversion(conversion)
        if rejected is not None:
            return reject(rejected, conversion.expression)
        try:
            affine = compile_affine(conversion.expression)
        except AffineExpressionError as error:
            return reject(
                ExclusionReason.NON_AFFINE_EXPRESSION,
                f"{conversion.expression}: {error}",
            )
        conversions.append(GeneratedConversion(conversion.units, affine))
    identifier = parameter.id.lower()
    if _IDENTIFIER.fullmatch(identifier) is None:
        return reject(ExclusionReason.DUPLICATE_IDENTIFIER, identifier)
    if identifier in taken:
        return reject(ExclusionReason.DUPLICATE_IDENTIFIER, identifier)
    return _Accepted(
        GeneratedParameter(
            identifier,
            parameter.id,
            name,
            parameter.description,
            addresses[0].address,
            width,
            parameter.capability,
            target,
            conversions[0],
            tuple(conversions[1:]),
        )
    )


def _check_conversion(conversion: RomRaiderConversion) -> ExclusionReason | None:
    if not conversion.units.strip():
        return ExclusionReason.MISSING_UNIT
    if conversion.storage_type is not None:
        return ExclusionReason.SIGNED_STORAGE
    if conversion.endian not in (None, "big"):
        return ExclusionReason.UNSUPPORTED_ENDIAN
    if conversion.has_replacements:
        return ExclusionReason.REPLACEMENTS
    return None


def _target(parameter: RomRaiderParameter) -> int | None:
    raw = parameter.target
    if raw is None:
        return 1
    if raw.strip() not in {"1", "2", "3"}:
        return None
    return int(raw)


def _classify_switch(switch: RomRaiderSwitch) -> _Accepted | _Rejected:
    raw = switch.target
    target = 1 if raw is None else (int(raw) if raw in {"1", "2", "3"} else None)
    if target is None:
        return _Rejected(
            ExcludedParameter(
                switch.id, switch.name, ExclusionReason.UNKNOWN_TARGET, raw or ""
            )
        )
    if target not in ENGINE_TARGETS:
        return _Rejected(
            ExcludedParameter(
                switch.id,
                switch.name,
                ExclusionReason.TCU_MODULE,
                f"switch, target={target}",
            )
        )
    identifier = switch.id.lower()
    return _Accepted(
        GeneratedSwitch(
            identifier,
            switch.id,
            switch.name,
            switch.description,
            switch.address,
            switch.bit,
            switch.capability_byte_index,
            target,
        )
    )


def render_module(catalog: GeneratedCatalog) -> str:
    """Render the generated module; the same catalogue always renders the same text."""
    lines = _header(catalog)
    lines.extend(
        [
            "",
            "from fractions import Fraction",
            "",
            "from subaru_mcp.catalog.generated_model import (",
            "    ExcludedParameter,",
            "    ExclusionReason,",
            "    GeneratedCatalog,",
            "    GeneratedConversion,",
            "    GeneratedParameter,",
            "    GeneratedSwitch,",
            ")",
            "from subaru_mcp.registry.affine import Affine",
            "from subaru_mcp.registry.model import Capability",
            "",
            f"SOURCE_FILE = {_quote(catalog.source_file)}",
            f"SOURCE_SHA256 = {_quote(catalog.source_sha256)}",
            f"SOURCE_VERSION = {_quote(catalog.source_version)}",
            f"ECUPARAM_COUNT = {catalog.ecuparam_count}",
            "",
            "",
            "PARAMETERS: tuple[GeneratedParameter, ...] = (",
        ]
    )
    for parameter in catalog.parameters:
        lines.extend(_render_parameter(parameter))
    lines.extend([")", "", "SWITCHES: tuple[GeneratedSwitch, ...] = ("])
    for switch in catalog.switches:
        lines.extend(_render_switch(switch))
    lines.extend([")", "", "EXCLUDED: tuple[ExcludedParameter, ...] = ("])
    for entry in catalog.excluded:
        lines.extend(_render_excluded(entry))
    lines.extend(
        [
            ")",
            "",
            "CATALOG = GeneratedCatalog(",
            "    PARAMETERS,",
            "    SWITCHES,",
            "    EXCLUDED,",
            "    ECUPARAM_COUNT,",
            "    SOURCE_FILE,",
            "    SOURCE_SHA256,",
            "    SOURCE_VERSION,",
            ")",
            "",
        ]
    )
    return "\n".join(lines)


def _header(catalog: GeneratedCatalog) -> list[str]:
    return [
        '"""Catalogue generated from the pinned RomRaider definition file.',
        "",
        "Do not edit by hand: run `python tools/build_catalog.py --source <file>` and",
        "commit the result. The generator is idempotent, and a test re-renders it from",
        "the file with the pinned hash.",
        "",
        f"Source: {catalog.source_file}",
        "  ROMRAIDER METRIC UNITS LOGGER DEFINITION FILE,",
        f"  version {catalog.source_version}, [en], RomRaider project.",
        f"  sha256(xml) = {catalog.source_sha256}",
        "",
        "RomRaider warns that its definitions come from reverse engineering and that",
        "its authors cannot guarantee every representation is exact. An entry here is",
        "a definition, not a permission: the capability bit decides what may be read.",
        '"""',
    ]


def _render_parameter(parameter: GeneratedParameter) -> list[str]:
    lines = [
        "    GeneratedParameter(",
        f"        id={_quote(parameter.id)},",
        f"        source_id={_quote(parameter.source_id)},",
    ]
    lines.extend(_render_text("name", parameter.name, "        "))
    lines.extend(_render_text("description", parameter.description, "        "))
    lines.extend(
        [
            f"        address=0x{parameter.address:06X},",
            f"        byte_length={parameter.byte_length},",
            "        capability=Capability("
            + f"{parameter.capability.byte_index}, "
            + f"{parameter.capability.bit}),",
            f"        target={parameter.target},",
        ]
    )
    lines.extend(_render_conversion("conversion", parameter.conversion, "        "))
    if parameter.alternates:
        lines.append("        alternates=(")
        for alternate in parameter.alternates:
            lines.extend(_render_conversion("", alternate, "            ", bare=True))
        lines.append("        ),")
    else:
        lines.append("        alternates=(),")
    lines.append("    ),")
    return lines


def _render_conversion(
    field: str, conversion: GeneratedConversion, indent: str, *, bare: bool = False
) -> list[str]:
    prefix = "GeneratedConversion(" if bare else f"{field}=GeneratedConversion("
    lines = [f"{indent}{prefix}"]
    lines.extend(_render_text("units", conversion.units, indent + "    "))
    slope = (
        f"Fraction({conversion.affine.slope.numerator}, "
        f"{conversion.affine.slope.denominator})"
    )
    offset = (
        f"Fraction({conversion.affine.offset.numerator}, "
        f"{conversion.affine.offset.denominator})"
    )
    inner_indent = indent + "    "
    single = f"{inner_indent}affine=Affine({slope}, {offset}),"
    if len(single) <= MAX_LINE:
        lines.append(single)
    else:
        lines.append(f"{inner_indent}affine=Affine(")
        lines.append(f"{inner_indent}    {slope}, {offset}")
        lines.append(f"{inner_indent}),")
    lines.append(f"{indent}),")
    return lines


def _render_switch(switch: GeneratedSwitch) -> list[str]:
    lines = [
        "    GeneratedSwitch(",
        f"        id={_quote(switch.id)},",
        f"        source_id={_quote(switch.source_id)},",
    ]
    lines.extend(_render_text("name", switch.name, "        "))
    lines.extend(_render_text("description", switch.description, "        "))
    lines.extend(
        [
            f"        address=0x{switch.address:06X},",
            f"        bit={switch.bit},",
            f"        capability_byte_index={switch.capability_byte_index},",
            f"        target={switch.target},",
            "    ),",
        ]
    )
    return lines


def _render_excluded(entry: ExcludedParameter) -> list[str]:
    lines = [
        "    ExcludedParameter(",
        f"        source_id={_quote(entry.source_id)},",
    ]
    lines.extend(_render_text("name", entry.name, "        "))
    lines.append(f"        reason=ExclusionReason.{entry.reason.name},")
    if entry.detail:
        lines.extend(_render_text("detail", entry.detail, "        "))
    lines.append("    ),")
    return lines


def _quote(text: str) -> str:
    """Double-quoted literal, so the rendered module matches the formatter."""
    out = ['"']
    for character in text:
        if character in {'"', "\\"}:
            out.append("\\" + character)
        elif character == "\n":
            out.append("\\n")
        elif character == "\t":
            out.append("\\t")
        elif ord(character) < 0x20:
            out.append(f"\\x{ord(character):02x}")
        else:
            out.append(character)
    out.append('"')
    return "".join(out)


def _render_text(field: str, text: str, indent: str) -> list[str]:
    """One literal per value: the formatter cannot split it, so it stays put.

    Implicit concatenation looks tidier, but the formatter joins whatever fits
    and the joined form differs from the one the generator wrote. A single
    literal is the only shape that survives both runs.
    """
    return [f"{indent}{field}={_quote(text)},"]
