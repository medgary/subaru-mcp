"""The five approved Hardware QA-02 operations and their fixed limits."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Literal


class Operation(StrEnum):
    ROUGHNESS_4 = "roughness-4"
    ROUGHNESS_ALL = "roughness-all"
    CONTEXT = "context"
    TIMING = "timing"
    IDLE = "idle"


@dataclass(frozen=True)
class Profile:
    stage: str
    operation: Operation
    engine_state: Literal["off", "idle"]
    ids: tuple[str, ...]
    cycles: int
    interval_ms: int

    @property
    def planned_count(self) -> int:
        return self.cycles * len(self.ids)


def sample_positions(profile: Profile) -> tuple[tuple[int, int, str], ...]:
    """Return immutable (seq, cycle, id) positions in execution order."""
    return tuple(
        (
            index + 1,
            1 + index // len(profile.ids),
            profile.ids[index % len(profile.ids)],
        )
        for index in range(profile.planned_count)
    )


ROUGHNESS_IDS = ("p70", "p63", "p64", "p69")
CONTEXT_IDS = ("p1", "p2", "p3", "p4")

PROFILES: tuple[Profile, ...] = (
    Profile("HW-07", Operation.ROUGHNESS_4, "off", ("p70",), 1, 0),
    Profile("HW-08", Operation.ROUGHNESS_ALL, "off", ROUGHNESS_IDS, 1, 250),
    Profile("HW-09", Operation.CONTEXT, "off", CONTEXT_IDS, 1, 250),
    Profile("HW-10", Operation.TIMING, "off", ROUGHNESS_IDS, 5, 250),
    Profile("HW-11", Operation.IDLE, "idle", ROUGHNESS_IDS + CONTEXT_IDS, 3, 500),
)

PROFILE_BY_OPERATION: Mapping[Operation, Profile] = MappingProxyType(
    {profile.operation: profile for profile in PROFILES}
)
PROFILE_BY_STAGE: Mapping[str, Profile] = MappingProxyType(
    {profile.stage: profile for profile in PROFILES}
)
