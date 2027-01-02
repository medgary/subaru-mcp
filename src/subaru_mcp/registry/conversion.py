"""The approved conversions, each as one affine pair and one unit.

RomRaider keeps a conversion as free text. The product keeps the same information
as ``a*x + b`` over exact rationals, so the reading path multiplies and adds two
numbers instead of choosing between named formulas. The names stay: they are the
catalogue's public identifiers, they appear in reports and in the directory
schema, and `convert_u8`/`convert_u16` remain the reference that every pair is
checked against over the whole domain of its width.

An unknown name is refused here rather than at the reading path: nothing may be
converted by a formula that was not approved, and nothing may be converted
without a unit.
"""

from collections.abc import Mapping
from fractions import Fraction
from types import MappingProxyType

from subaru_mcp.registry.affine import Affine

IDENTITY = "identity"

# The pairs are written as fractions, not as decimals: `x*100/255` is exactly
# 100/255, and rounding it to a double here would make the catalogue disagree with
# the file it was generated from.
APPROVED_CONVERSIONS: Mapping[str, Affine] = MappingProxyType(
    {
        IDENTITY: Affine(Fraction(1), Fraction(0)),
        "percent_u8": Affine(Fraction(100, 255), Fraction(0)),
        "temperature_offset_40": Affine(Fraction(1), Fraction(-40)),
        "signed_percent_u8": Affine(Fraction(100, 128), Fraction(-100)),
        "rpm_quarter": Affine(Fraction(1, 4), Fraction(0)),
        "maf_gs": Affine(Fraction(1, 100), Fraction(0)),
    }
)

# A conversion only reads the width it was approved for. `identity` is absent on
# purpose: it passes raw blocks through and takes any width up to the SSM limit.
CONVERSION_WIDTHS: Mapping[str, tuple[int, ...]] = MappingProxyType(
    {
        "percent_u8": (1,),
        "temperature_offset_40": (1,),
        "signed_percent_u8": (1,),
        "rpm_quarter": (2,),
        "maf_gs": (2,),
    }
)

# A catalogue entry carries one value of one or two bytes; wider raw blocks never
# reach a conversion.
CATALOG_WIDTHS = (1, 2)


class UnknownConversionError(ValueError):
    """A conversion name outside the approved table."""


def affine_of(conversion: str) -> Affine:
    """Return the approved pair for a conversion name; never guess."""
    try:
        return APPROVED_CONVERSIONS[conversion]
    except (KeyError, TypeError):
        raise UnknownConversionError(f"Unknown conversion: {conversion!r}") from None


def widths_of(conversion: str) -> tuple[int, ...]:
    """Return the widths a conversion was approved for, empty for any width."""
    affine_of(conversion)
    return CONVERSION_WIDTHS.get(conversion, ())


def convert_by_pair(conversion: str, raw: int) -> Fraction:
    """Exact value of one raw reading, without consulting any other formula."""
    return affine_of(conversion).apply(raw)


def validate_catalog_conversion(conversion: str, unit: str, byte_length: int) -> None:
    """Refuse a catalogue entry whose conversion, unit or width is not approved."""
    affine_of(conversion)
    if not isinstance(unit, str) or not unit.strip():
        raise UnknownConversionError("Conversion without a unit")
    if type(byte_length) is not int or byte_length not in CATALOG_WIDTHS:
        raise UnknownConversionError("Conversion width must be one or two bytes")
    allowed = widths_of(conversion)
    if allowed and byte_length not in allowed:
        raise UnknownConversionError("Conversion does not match the value width")
