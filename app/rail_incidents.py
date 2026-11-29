"""What a National Rail disruption actually is.

Station notices say little ("A reduced CrossCountry service is in operation
on some routes"). National Rail's incident records (Disruptions API, found
through each train company's service indicators) say why, where and until
when: "There is a shortage of CrossCountry train crew available today",
"Between Leeds and Bristol Temple Meads ...". This turns those records into
short facts for a journey: the headline, the cause, the routes affected,
whether it is planned, and the National Rail page.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Callable

from .station_knowledge import plain

_PARAGRAPH = re.compile(r"<p[^>]*>(.*?)</p>", re.I | re.S)


def slug(url: str | None) -> str:
    """'https://www.nationalrail.co.uk/service-disruptions/reduced-xc-20261127/' -> 'reduced-xc-20261127'."""
    parts = [part for part in str(url or "").split("?")[0].split("/") if part]
    return parts[-1].lower() if parts else ""


def _when(value) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def describe(record: dict | None) -> dict | None:
    """{"summary", "cause", "routes", "operators", "planned", "starts", "ends", "link"} from an incident record."""
    record = (record or {}).get("incident", record) if isinstance(record, dict) else None
    if not isinstance(record, dict) or not record.get("summary"):
        return None
    if str(record.get("status") or "Active").casefold() not in {"active", ""}:
        return None
    paragraphs = [plain(p) for p in _PARAGRAPH.findall(str(record.get("description") or ""))]
    paragraphs = [p for p in paragraphs if p]
    cause = paragraphs[0] if paragraphs else None
    routes = "; ".join(p for p in (plain(r.get("routeDetails")) for r in record.get("affectedRoutes") or [] if isinstance(r, dict)) if p)
    link = next((l.get("uri") for l in record.get("disruptionLinks") or []
                 if isinstance(l, dict) and str(l.get("uri") or "").startswith("https://")), None)
    return {
        "id": record.get("id"),
        "summary": plain(record.get("summary")),
        "cause": cause if cause and cause.casefold() != str(plain(record.get("summary")) or "").casefold() else None,
        "routes": routes or None,
        "operators": [str(o.get("tocName")) for o in record.get("affectedOperators") or [] if isinstance(o, dict) and o.get("tocName")],
        "planned": bool(record.get("isPlanned")),
        "starts": record.get("startDateTime"),
        "ends": record.get("endDateTime"),
        "link": link,
    }


def active_at(incident: dict, when: datetime | None) -> bool:
    if when is None:
        return True
    starts, ends = _when(incident.get("starts")), _when(incident.get("ends"))
    if starts and when < starts:
        return False
    return not (ends and when > ends)


def mentions(routes: str | None, names: list[str]) -> bool:
    """Does a route description name one of these stations ("Birmingham New Street")?"""
    text = str(routes or "").casefold()
    return any(name and re.search(r"\b" + re.escape(name.casefold()) + r"\b", text) for name in names)


class IncidentIndex:
    """Incident ids by train company and by page, from the service indicators."""

    def __init__(self, indicators: list | None, fetch: Callable[[str], dict | None]) -> None:
        self.by_operator: dict[str, list[str]] = {}
        self.by_slug: dict[str, str] = {}
        self._fetch = fetch
        self._cache: dict[str, dict | None] = {}
        for row in indicators or []:
            if not isinstance(row, dict):
                continue
            from .line_status import _TOC_NAMES
            from .train_identity import ATOC_OPERATOR_NAMES
            code = str(row.get("tocCode") or "").strip().upper()
            name = _TOC_NAMES.get(code) or ATOC_OPERATOR_NAMES.get(code) or str(row.get("tocName") or "").strip()
            for group in row.get("tocServiceGroup") or []:
                ident = str((group or {}).get("currentDisruption") or "").strip()
                if not ident:
                    continue
                # Under both names: "West Midlands Railway" is "West Midlands Trains" in the timetable.
                for key in {name.casefold(), str(row.get("tocName") or "").strip().casefold()}:
                    rows = self.by_operator.setdefault(key, [])
                    if ident not in rows:
                        rows.append(ident)
                if (group or {}).get("customURL"):
                    self.by_slug[slug(group["customURL"])] = ident

    def get(self, ident: str) -> dict | None:
        if ident not in self._cache:
            try:
                self._cache[ident] = describe(self._fetch(ident))
            except Exception:
                self._cache[ident] = None
        return self._cache[ident]

    def for_link(self, url: str | None) -> dict | None:
        ident = self.by_slug.get(slug(url))
        return self.get(ident) if ident else None

    def for_operator(self, operator: str | None) -> list[str]:
        return list(self.by_operator.get(str(operator or "").strip().casefold(), []))
