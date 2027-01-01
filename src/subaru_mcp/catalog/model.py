"""Immutable, offline metadata. No file discovery or runtime evaluation."""

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field, replace
from typing import Any, Never

from subaru_mcp.hardware_qa02.catalog import TRUSTED_BY_ID
from subaru_mcp.obd.pids import PID_LENGTHS
from subaru_mcp.registry.model import ENGINE_TARGETS, Capability

SCHEMA = "subaru-catalog/1"
REVISION = "94c2df3ca4b92e55a30b9350eed05eda368265d0"
BASE = "9738a14223fda375d87e5d587899b09cc4d94808"
OBD_HASH = "a410c9dc53150c5e5b03b146b432bfbca823957b139c0b842f4ae72afcb8fa14"
XML_PATH = "tools/romraider/logger_METRIC_EN_v370.xml.gz"
XML_HASH = "2bec1fd8b2836d5725f2953d45c80c9018b767783bd9be97ab098b040bc87d19"
XML_DIGEST = "e5fa42e381eae904437f87319bd891cc497340d1c4758dde6f652f8eeeccc68f"
INDEX_PATH = "app/src/main/assets/romraider_ssm.json"


def invalid(*_: object) -> Never:
    raise ValueError("invalid_argument")


def _unique(items: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(items)
    if len(result) != len(items):
        invalid()
    return result


def strict(data: bytes, limit: int = 65536) -> dict[str, Any]:
    if type(data) is not bytes or len(data) > limit:
        invalid()
    try:
        result = json.loads(
            data.decode("utf8"),
            object_pairs_hook=_unique,
            parse_constant=invalid,
            parse_float=invalid,
        )
    except (ValueError, RecursionError):
        raise ValueError("invalid_argument") from None
    if not isinstance(result, dict):
        invalid()
    return result


def digest(value: object) -> str:
    data = json.dumps(
        value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return "sha256:" + hashlib.sha256(data.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class Origin:
    path: str
    selector: str
    reason: str
    primary_path: str | None = None
    primary_hash: str | None = None
    unpacked_hash: str | None = None


@dataclass(frozen=True, slots=True)
class Entry:
    key: str
    en: str
    ru: str
    group: str
    aliases: tuple[str, ...]
    kind: str
    source_id: str
    revision: str
    source_hash: str
    capability: Capability | None = None
    address: int | None = None
    width: int = 0
    target: int = 1
    conversion: str = "unavailable"
    unit: str | None = None
    formula: str = "unsupported"
    ambiguous: bool = False
    version: str = "1"
    conversion_version: str = "1"
    bit: int | None = None
    rom_keys: tuple[str, ...] = field(default=(), repr=False)
    _built_digest: str = field(default="", init=False, repr=False, compare=False)
    _catalog_version: str = field(default="", init=False, repr=False, compare=False)

    @property
    def origin(self) -> Origin:
        if self.kind == "obd":
            return Origin(
                "src/subaru_mcp/obd/pids.py",
                "PID_LENGTHS/" + self.source_id,
                "fixed_decoder",
            )
        if self.revision == "fixture-1":
            return Origin("synthetic", self.source_id, "test_fixture")
        section = {
            "parameter": "params",
            "switch": "switches",
            "extended": "ecuparams",
        }[self.kind]
        reason = {
            "verified": "qa02_mapping",
            "conflict": "conflicting_scales",
            "candidate": "conditional_avcs",
            "unsupported": "no_approved_decoder",
        }[self.formula]
        return Origin(
            INDEX_PATH,
            section + "/" + self.source_id,
            "ambiguous" if self.ambiguous else reason,
            XML_PATH,
            XML_HASH,
            XML_DIGEST,
        )

    def matches_rom(self, key: str | None) -> bool:
        """Exact presence only. Never return an address or establish identity."""
        self.require_built()
        return (
            self.kind == "extended"
            and type(key) is str
            and bool(key)
            and digest(key) in self.rom_keys
        )

    @property
    def protocol(self) -> str:
        return "obd" if self.kind == "obd" else "ssm"

    @property
    def fingerprint(self) -> str:
        data = asdict(self)
        del data["_built_digest"]
        del data["_catalog_version"]
        return digest([data, asdict(self.origin)])

    def require_built(self, version: str | None = None) -> None:
        if version is not None and version != self._catalog_version:
            invalid()
        if not self._built_digest or self._built_digest != self.fingerprint:
            invalid()

    def _bind(self, version: str) -> "Entry":
        entry = replace(self)
        object.__setattr__(entry, "_built_digest", entry.fingerprint)
        object.__setattr__(entry, "_catalog_version", version)
        return entry


@dataclass(frozen=True, slots=True)
class Catalog:
    entries: tuple[Entry, ...]
    version: str = field(init=False)

    def __post_init__(self) -> None:
        items = tuple(self.entries)
        for item in items:
            _validate(item)
            item.require_built()
        ordered = tuple(sorted(items, key=lambda item: item.key))
        if not ordered or len({e.key for e in ordered}) != len(ordered):
            invalid()
        object.__setattr__(
            self, "version", digest([SCHEMA, *[e.fingerprint for e in ordered]])
        )
        object.__setattr__(
            self, "entries", tuple(e._bind(self.version) for e in ordered)
        )

    def get(self, key: str) -> Entry:
        for record in self.entries:
            if record.key == key:
                return record
        raise ValueError("parameter_unknown")


_OBD = {
    4: ("load", "Engine load", "Нагрузка двигателя", "%", "engine"),
    5: ("coolant", "Coolant temperature", "Температура ОЖ", "C", "engine"),
    6: (
        "stft",
        "Short term fuel trim",
        "Краткосрочная топливная коррекция",
        "%",
        "fuel",
    ),
    7: ("ltft", "Long term fuel trim", "Долгосрочная топливная коррекция", "%", "fuel"),
    11: (
        "map",
        "Manifold absolute pressure",
        "Абсолютное давление во впуске",
        "kPa",
        "air",
    ),
    12: ("rpm", "Engine speed", "Обороты двигателя", "rpm", "engine"),
    13: ("speed", "Vehicle speed", "Скорость автомобиля", "km/h", "vehicle"),
    14: ("timing", "Timing advance", "Опережение зажигания", "deg", "ignition"),
    15: ("iat", "Intake air temperature", "Температура воздуха на впуске", "C", "air"),
    16: ("maf", "Mass air flow", "Массовый расход воздуха", "g/s", "air"),
    17: ("throttle", "Throttle position", "Положение дросселя", "%", "air"),
    51: ("baro", "Barometric pressure", "Атмосферное давление", "kPa", "air"),
}


def _publish(entries: list[Entry]) -> Catalog:
    """Bind the output of the two closed builders before exposing records."""
    return Catalog(tuple(e._bind("") for e in entries))


def obd_entries() -> list[Entry]:
    if set(PID_LENGTHS) != {0, *_OBD}:
        invalid()
    return [
        Entry(
            key,
            en,
            ru,
            group,
            aliases(group),
            "obd",
            str(pid),
            BASE,
            OBD_HASH,
            address=pid,
            width=PID_LENGTHS[pid],
            conversion=key,
            unit=unit,
            formula="verified",
        )
        for pid, (key, en, ru, unit, group) in _OBD.items()
    ]


_QA02_TARGET = 1


def aliases(group: str) -> tuple[str, ...]:
    return {
        "avcs": ("avcs", "vvt", "распредвал", "фазы газораспределения"),
        "roughness": ("неровность", "roughness", "пропуски"),
        "fuel": ("топливные коррекции", "fuel trim"),
        "engine": ("motor", "двигатель"),
        "air": ("воздух", "intake"),
        "ignition": ("зажигание", "spark"),
        "vehicle": ("автомобиль", "car"),
        "extended": ("rom", "калибровка"),
    }.get(group, ())


def standard(
    key: str,
    en: str,
    ru: str,
    cap: Capability,
    address: int,
    width: int,
    target: int,
    revision: str,
    source_hash: str,
    ambiguous: bool = False,
) -> Entry:
    group = "engine"
    conversion = "unavailable"
    unit = None
    formula = "unsupported"
    if key in TRUSTED_BY_ID:
        d = TRUSTED_BY_ID[key]
        # All eight QA-02 records are one byte at the engine module in the source file.
        if (d.address, d.capability, 1, _QA02_TARGET) != (address, cap, width, target):
            invalid()
        group = "fuel" if key in ("p1", "p2", "p3", "p4") else "roughness"
        conversion, unit, formula = d.conversion, d.unit, "verified"
    elif key in ("p48", "p49", "p50", "p51", "p52", "p53"):
        if (width, target) != (1, _QA02_TARGET):
            invalid()
        group = "avcs"
        if key in ("p52", "p53"):
            formula = "conflict"
        else:
            formula = "candidate"
            conversion, unit = (
                ("angle", "deg") if key in ("p48", "p49") else ("percent_u8", "%")
            )
    return Entry(
        key,
        en,
        ru,
        group,
        aliases(group),
        "parameter",
        key.upper(),
        revision,
        source_hash,
        cap,
        address,
        width,
        target,
        conversion,
        unit,
        formula,
        ambiguous,
    )


def _validate(e: Entry) -> None:
    """Recheck the public fields and privileged metadata before publication."""
    if (
        type(e) is not Entry
        or type(e.key) is not str
        or not re.fullmatch("[a-z][a-z0-9_]{0,63}", e.key)
        or type(e.aliases) is not tuple
        or e.revision not in (BASE, REVISION, "fixture-1")
        or e.version != "1"
        or e.conversion_version != "1"
        or type(e.ambiguous) is not bool
        or type(e.target) is not int
        or e.target not in ENGINE_TARGETS
        or type(e.width) is not int
        or any(
            type(t) is not str
            or not 1 <= len(t) <= 128
            or not t.strip()
            or re.search(r"[^\w /#():«».*%-]|0[xX][\da-fA-F]+|:/|\.\.", t)
            for t in (e.en, e.ru, *e.aliases)
        )
    ):
        invalid()
    if e.kind == "obd":
        if type(e.address) is not int or e not in obd_entries():
            invalid()
        return
    if e.kind == "extended":
        if (
            e.address is not None
            or e.width != 0
            or e.capability is not None
            or e.formula != "unsupported"
            or e.unit is not None
            or e.conversion != "unavailable"
            or e.group != "extended"
            or e.aliases != aliases("extended")
        ):
            invalid()
        return
    _validate_ssm(e)


def _validate_ssm(e: Entry) -> None:
    cap = e.capability
    if (
        type(e.address) is not int
        or not 0 <= e.address <= 0xFFFFFF
        or e.width not in (1, 2)
        or type(cap) is not Capability
        or type(cap.byte_index) is not int
        or not 8 <= cap.byte_index <= 253
        or type(cap.bit) is not int
        or not 0 <= cap.bit <= 7
    ):
        invalid()
    if e.kind == "switch":
        if (
            e.group != "switches"
            or e.aliases != ("переключатель", "switch")
            or e.formula != "unsupported"
            or e.unit is not None
            or e.conversion != "unavailable"
            or type(e.bit) is not int
            or not 0 <= e.bit <= 7
        ):
            invalid()
        return
    if e.kind != "parameter":
        invalid()
    if e.key.startswith("demo"):
        if (
            e.formula != "candidate"
            or e.group != "engine"
            or e.aliases != ("канал", "gauge")
            or (e.conversion, e.unit)
            not in (("identity", "count"), ("percent_u8", "%"))
        ):
            invalid()
        return
    _validate_standard(e, cap, e.address)


def _validate_standard(e: Entry, cap: Capability, address: int) -> None:
    expected = standard(
        e.key,
        e.en,
        e.ru,
        cap,
        address,
        e.width,
        e.target,
        e.revision,
        e.source_hash,
        e.ambiguous,
    )
    if (e.group, e.aliases, e.conversion, e.unit, e.formula) != (
        expected.group,
        expected.aliases,
        expected.conversion,
        expected.unit,
        expected.formula,
    ):
        invalid()


def demo(extra: bytes | None = None) -> Catalog:
    """Synthetic selection for offline examples. Extra one-byte gauges remain unapproved."""
    entries = obd_entries()
    for key, d in TRUSTED_BY_ID.items():
        assert d.capability is not None
        ru = {
            "p1": "Нагрузка",
            "p2": "Температура ОЖ",
            "p3": "Коррекция смеси",
            "p4": "Обучение смеси",
        }.get(key, "Неровность цилиндра " + d.name[-1])
        entries.append(
            standard(
                key, d.name, ru, d.capability, d.address, 1, 1, "fixture-1", "fixture"
            )
        )
    for i in range(6):
        side = "Left" if i % 2 else "Right"
        label = ("VVT angle", "OCV duty", "OCV current")[i // 2]
        ru = ("Угол", "Скважность OCV", "Ток OCV")[i // 2] + (
            " слева" if i % 2 else " справа"
        )
        entries.append(
            standard(
                f"p{48 + i}",
                label + " " + side,
                ru,
                Capability(14, 7 - i),
                1000 + i,
                1,
                1,
                "fixture-1",
                "fixture",
            )
        )
    entries.append(
        Entry(
            "e1",
            "ROM gauge",
            "Параметр калибровки",
            "extended",
            aliases("extended"),
            "extended",
            "E1",
            "fixture-1",
            "fixture",
            ambiguous=True,
            rom_keys=(digest("DEMO-A"), digest("DEMO-B")),
        )
    )
    if extra is not None:
        _extend_demo(entries, extra)
    return _publish(entries)


def _extend_demo(entries: list[Entry], extra: bytes) -> None:
    obj = strict(extra)
    ids = obj.get("extra")
    if (
        set(obj) != {"schema", "extra"}
        or obj["schema"] != SCHEMA
        or not isinstance(ids, list)
        or len(ids) > 128
    ):
        invalid()
    for row in ids:
        if isinstance(row, dict):
            if set(row) != {"channel", "conversion", "byte", "bit"}:
                invalid()
            n = row["channel"]
            conv = row["conversion"]
            byte, bit = row["byte"], row["bit"]
            if (
                conv not in ("identity", "percent_u8")
                or type(byte) is not int
                or not 8 <= byte <= 253
                or type(bit) is not int
                or not 0 <= bit <= 7
            ):
                invalid()
        else:
            n, conv, byte, bit = row, "identity", 8, 0
        if type(n) is not int or not 1 <= n <= 128:
            invalid()
        entries.append(
            Entry(
                f"demo{n}",
                f"Test gauge {n}",
                f"Тестовый канал {n}",
                "engine",
                ("канал", "gauge"),
                "parameter",
                f"DEMO{n}",
                "fixture-1",
                digest([n, conv, byte, bit]),
                Capability(byte, bit),
                2000 + n,
                1,
                conversion=conv,
                formula="candidate",
                unit="count" if conv == "identity" else "%",
            )
        )
