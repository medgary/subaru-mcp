"""Shapes of the generated catalogue.

They live apart from the generator so the generated module imports data shapes
and nothing that can re-read the definition file.
"""

from dataclasses import dataclass
from enum import StrEnum

from subaru_mcp.registry.affine import Affine
from subaru_mcp.registry.model import Capability


class ExclusionReason(StrEnum):
    """Why a definition from the file is not a readable catalogue entry."""

    TCU_MODULE = "tcu_module"
    NON_ADJACENT_ADDRESSES = "non_adjacent_addresses"
    UNSUPPORTED_WIDTH = "unsupported_width"
    MISSING_UNIT = "missing_unit"
    SIGNED_STORAGE = "signed_storage"
    UNSUPPORTED_ENDIAN = "unsupported_endian"
    REPLACEMENTS = "replacements"
    UNKNOWN_TARGET = "unknown_target"
    NON_AFFINE_EXPRESSION = "non_affine_expression"
    DUPLICATE_IDENTIFIER = "duplicate_identifier"
    BIT_IN_ADDRESS = "bit_in_address"
    COMPUTED = "computed"


@dataclass(frozen=True)
class GeneratedConversion:
    """One unit of one parameter: a name and the exact affine pair behind it."""

    units: str
    affine: Affine


@dataclass(frozen=True)
class GeneratedParameter:
    """A readable catalogue entry: one address, one or two bytes, one pair."""

    id: str
    source_id: str
    name: str
    description: str
    address: int
    byte_length: int
    capability: Capability
    target: int
    conversion: GeneratedConversion
    alternates: tuple[GeneratedConversion, ...]


@dataclass(frozen=True)
class GeneratedSwitch:
    """A flag the file defines: a bit of a byte, outside the readable set."""

    id: str
    source_id: str
    name: str
    description: str
    address: int
    bit: int
    capability_byte_index: int
    target: int


@dataclass(frozen=True)
class ExcludedParameter:
    """A definition that is named but not readable, with the reason kept."""

    source_id: str
    name: str
    reason: ExclusionReason
    detail: str = ""


@dataclass(frozen=True)
class GeneratedCatalog:
    """Everything the generator produced, in one value."""

    parameters: tuple[GeneratedParameter, ...]
    switches: tuple[GeneratedSwitch, ...]
    excluded: tuple[ExcludedParameter, ...]
    ecuparam_count: int
    source_file: str
    source_sha256: str
    source_version: str

    def reason_counts(self) -> dict[str, int]:
        """How many definitions fell out, by reason."""
        counts: dict[str, int] = {}
        for entry in self.excluded:
            counts[entry.reason.value] = counts.get(entry.reason.value, 0) + 1
        return counts
