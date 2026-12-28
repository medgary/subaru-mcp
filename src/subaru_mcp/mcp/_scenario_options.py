"""Strict local CLI parsing for Sprint 08.3 scenario options."""

import argparse
import re
from collections.abc import Sequence
from typing import Any

from subaru_mcp.recording._scenario import MAX_SCENARIO_STEP
from subaru_mcp.registry.model import ParameterRegistry, Protocol
from subaru_mcp.simulator.diagnostic import scenario_names
from subaru_mcp.telemetry.capture import ThresholdRule

_STEP_PATTERN = re.compile(r"(?:0|[1-9][0-9]*)")
_INTEGER_PATTERN = re.compile(r"(?:0|[1-9][0-9]*|-[1-9][0-9]*)")
_LIMITS: dict[Protocol, dict[str, tuple[str, int, int]]] = {
    Protocol.OBD: {
        "rpm": ("rpm", 0, 16383),
        "coolant": ("C", -40, 215),
        "load": ("%", 0, 100),
    },
    Protocol.SSM: {
        "roughness_1": ("count", 0, 255),
        "roughness_2": ("count", 0, 255),
        "roughness_3": ("count", 0, 255),
        "roughness_4": ("count", 0, 255),
    },
}


def normalize_local_argv(argv: Sequence[str]) -> list[str]:
    """Let --trigger=ID UNIT THRESHOLD reach the same nargs=3 parser."""
    normalized: list[str] = []
    for argument in argv:
        if argument.startswith("--trigger="):
            normalized.extend(("--trigger", argument.removeprefix("--trigger=")))
        else:
            normalized.append(argument)
    return normalized


class OnceAction(argparse.Action):
    """Store an option once and reject any repeat with the safe parser error."""

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: Any,
        option_string: str | None = None,
    ) -> None:
        marker = f"_{self.dest}_provided"
        if getattr(namespace, marker, False):
            parser.error("repeated option")
        setattr(namespace, self.dest, values)
        setattr(namespace, marker, True)


def scenario_name(value: str) -> str:
    if type(value) is not str or value not in scenario_names():
        raise argparse.ArgumentTypeError("invalid scenario")
    return value


def scenario_step(value: str) -> int:
    if type(value) is not str or not _STEP_PATTERN.fullmatch(value):
        raise argparse.ArgumentTypeError("invalid scenario step")
    step = int(value)
    if not 0 <= step <= MAX_SCENARIO_STEP:
        raise argparse.ArgumentTypeError("invalid scenario step")
    return step


def trigger_rule(
    values: Sequence[str], protocol: Protocol, registry: ParameterRegistry
) -> ThresholdRule:
    """Validate one D3 triple against both the registry and CLI experiment limits."""
    if len(values) != 3 or any(type(value) is not str for value in values):
        raise ValueError("invalid trigger")
    parameter_id, unit, raw_threshold = values
    limits = _LIMITS[protocol].get(parameter_id)
    if limits is None:
        raise ValueError("invalid trigger")
    expected_unit, minimum, maximum = limits
    if unit != expected_unit:
        raise ValueError("invalid trigger")
    try:
        definition = registry.get(parameter_id)
    except KeyError as exc:
        raise ValueError("invalid trigger") from exc
    if definition.protocol is not protocol or definition.unit != unit:
        raise ValueError("invalid trigger")
    if not _INTEGER_PATTERN.fullmatch(raw_threshold):
        raise ValueError("invalid trigger")
    threshold = int(raw_threshold)
    if not minimum <= threshold <= maximum:
        raise ValueError("invalid trigger")
    return ThresholdRule(parameter_id, unit, threshold)
