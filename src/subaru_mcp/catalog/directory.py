import re
import secrets
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any, NotRequired, TypedDict

from .model import Catalog, Entry, invalid, strict
from .policy import Session, evaluate


class Card(TypedDict):
    parameter_id: str
    name: str
    name_en: str
    name_ru: str
    description_ru: str
    aliases: list[str]
    group: str
    protocol: str
    unit: str | None
    unit_status: str
    definition_status: str
    support_status: str
    formula_status: str
    admission_status: str
    reasons: list[str]
    provenance: dict[str, str]
    conversion: NotRequired[dict[str, str]]
    requirements: NotRequired[list[str]]
    contract_version: NotRequired[str]
    catalog_version: NotRequired[str]


class Page(TypedDict):
    contract_version: str
    catalog_version: str
    items: list[Card]
    next_cursor: str | None


def _request(
    request: dict[str, Any] | bytes, s: Session | None, detail: bool
) -> dict[str, Any]:
    if isinstance(request, bytes):
        request = strict(request)
    allowed = (
        {"parameter_id"}
        if detail
        else {"query", "limit", "cursor", "protocol", "group"}
    )
    if type(request) is not dict or set(request) - allowed - {"session_id"}:
        invalid()
    if detail and "parameter_id" not in request:
        invalid()
    for field, v in request.items():
        if field == "limit":
            if type(v) is not int or not 1 <= v <= 50:
                invalid()
            continue
        if type(v) is not str or re.search(r"[\ud800-\udfff]", v):
            invalid()
        if field in ("group", "parameter_id") and not re.fullmatch(
            "[a-z][a-z0-9_]{0,63}", v
        ):
            invalid()
        if field == "protocol" and v not in ("obd", "ssm"):
            invalid()
        if field == "query" and not 1 <= len(v) <= 80:
            invalid()
        if field == "cursor" and not re.fullmatch("[A-Za-z0-9_-]{1,128}", v):
            invalid()
    if request.get("session_id") != (s.session_id if s else None):
        invalid()
    return request.copy()


def _card(e: Entry, s: Session | None, version: str, detail: bool) -> Card:
    support, admission, reasons = evaluate(e, s, version)
    label = (
        "synthetic-fixture"
        if e.revision == "fixture-1"
        else ("OBD" if e.protocol == "obd" else "SSM v370")
    )
    description = {
        "switch": "Состояние переключателя",
        "extended": "Зависит от калибровки ЭБУ",
        "obd": "Показатель OBD",
    }.get(e.kind, "Показатель SSM")
    if e.ambiguous:
        description += " (несколько вариантов)"
    elif e.formula == "conflict":
        description += " (конфликт преобразований)"
    elif e.formula == "unsupported":
        description += " (преобразование не проверено)"
    result: Card = {
        "parameter_id": e.key,
        "name": e.en,
        "name_en": e.en,
        "name_ru": e.ru,
        "description_ru": f"{description} — {e.ru}",
        "aliases": list(e.aliases),
        "group": e.group,
        "protocol": e.protocol,
        "unit": e.unit,
        "unit_status": e.formula if e.unit else "withheld",
        "definition_status": "ambiguous" if e.ambiguous else "defined",
        "support_status": support,
        "formula_status": e.formula,
        "admission_status": admission,
        "reasons": reasons,
        "provenance": {
            "source_label": label,
            "source_revision": e.revision,
            "definition_digest": e.fingerprint,
        },
    }
    if detail:
        requirements = [
            "capability_bit_set",
            "owner_admission",
            "conditional_conversion"
            if e.formula == "candidate"
            else "conversion_verified",
        ]
        if e.protocol == "ssm":
            requirements.insert(0, "exact_identity_binding")
        result["requirements"] = requirements
        result["conversion"] = {
            "id": e.conversion,
            "version": e.conversion_version,
            "status": e.formula,
        }
    return result


class Directory:
    """Single-process query scope. Session evidence comes from the caller."""

    def __init__(self, catalog: Catalog, clock: Callable[[], float] = time.monotonic):
        self._catalog = catalog
        self._clock = clock
        self._pages: OrderedDict[str, tuple[float, tuple[object, ...], int]] = (
            OrderedDict()
        )

    def search(
        self, request: dict[str, Any] | bytes, session: Session | None = None
    ) -> Page:
        req = _request(request, session, False)
        query = req.get("query", "")
        group = req.get("group")
        protocol = req.get("protocol")
        limit = req.get("limit", 20)
        scope = (
            self._catalog.version,
            query,
            group,
            protocol,
            limit,
            req.get("session_id"),
        )
        start = 0
        now = self._clock()
        if "cursor" in req:
            page = self._pages.get(req["cursor"])
            if page is None or page[0] <= now or page[1] != scope:
                invalid()
            start = page[2]
        matches = [
            e
            for e in self._catalog.entries
            if (not group or group == e.group)
            and (not protocol or protocol == e.protocol)
            and any(
                query.casefold() in text.casefold()
                for text in (e.key, e.en, e.ru, e.group, *e.aliases)
            )
        ]
        end = start + limit
        cursor = None
        if end < len(matches):
            cursor = secrets.token_urlsafe(24)
            self._pages[cursor] = (now + 300, scope, end)
            if len(self._pages) > 256:
                self._pages.popitem(last=False)
        return {
            "contract_version": "live-mcp/1",
            "catalog_version": self._catalog.version,
            "items": [
                _card(e, session, self._catalog.version, False)
                for e in matches[start:end]
            ],
            "next_cursor": cursor,
        }

    def info(
        self, request: dict[str, Any] | bytes, session: Session | None = None
    ) -> Card:
        req = _request(request, session, True)
        e = self._catalog.get(req["parameter_id"])
        if e.ambiguous:
            raise ValueError("parameter_ambiguous")
        result = _card(e, session, self._catalog.version, True)
        result["contract_version"] = "live-mcp/1"
        result["catalog_version"] = self._catalog.version
        return result
