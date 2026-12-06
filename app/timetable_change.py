"""How a new railway timetable changes Britain's trains, and whether it delivers.

The schedule database is rebuilt from Network Rail's full extract, which
holds only schedules valid from today on: once a timetable change has
passed, the old timetable is gone. So each day's timetable is summarised
and kept (a few hundred kilobytes a day):

* each operator's trains and replacement buses;
* each station's departures, first and last train, by operator;
* trains and journey times between station pairs that touch one of the
  busiest stations (and every train's end-to-end run).

A day still to come is summarised again each day until it arrives, so a
timetable loaded late, or changed at short notice, is what is kept.

Two days of the same kind (weekday, Saturday, Sunday) either side of a
change are then compared, for each operator on its fullest day of that
kind, so one day of engineering works does not read as a cut.
"""
from __future__ import annotations

import gzip
import json
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

HUB_COUNT = 150            # pairs touching one of the busiest stations are kept
SNAPSHOT_AHEAD_DAYS = 8
MIN_SERVICES = 2000        # a smaller day means the timetable was not loaded: not kept
BUS_CATEGORIES = {"BR", "BS"}
# Passenger operators on Network Rail's timetable that the live map does not
# name as everyday operators (charters are named only here, so they still
# read as specials elsewhere).
EXTRA_OPERATOR_NAMES = {"TW": "Tyne and Wear Metro", "SJ": "Sheffield Supertram", "NY": "North Yorkshire Moors Railway",
                        "LS": "Locomotive Services", "WR": "West Coast Railways", "TY": "Vintage Trains"}


# ---- when timetables change ---------------------------------------------
def _nth_sunday(year: int, month: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(6 - first.weekday()) % 7 + 7 * (n - 1))


def change_dates(year: int) -> list[date]:
    """Britain's timetable change days: the third Sunday of May and the second Sunday of December."""
    return [_nth_sunday(year, 5, 3), _nth_sunday(year, 12, 2)]


def nearest_change(today: date) -> date:
    """The change being tracked: the next one within six weeks, otherwise the last one."""
    days = sorted(d for y in (today.year - 1, today.year, today.year + 1) for d in change_dates(y))
    upcoming = [d for d in days if d > today]
    if upcoming and (upcoming[0] - today).days <= 42:
        return upcoming[0]
    return max(d for d in days if d <= today)


def kind_of(day: date) -> str:
    return "saturday" if day.weekday() == 5 else "sunday" if day.weekday() == 6 else "weekday"


# ---- one day's timetable -------------------------------------------------
def hubs(limit: int = HUB_COUNT) -> set[str]:
    from .seo_pages import station_usage
    station_usage("")
    from . import seo_pages
    stations = (seo_pages._USAGE or {}).get("stations") or {}
    ranked = sorted((row.get("rank") or 10**6, crs) for crs, row in stations.items())
    return {crs for _, crs in ranked[:limit]}


def snapshot(planner, day: date, hub_codes: set[str] | None = None) -> dict:
    """A summary of one day's passenger timetable (see the module notes)."""
    from .rail_planner import _clock
    from .train_identity import ATOC_OPERATOR_NAMES
    hub_codes = hub_codes if hub_codes is not None else hubs()
    planner._load_stations()
    crs_of = {t: crs for crs, row in planner.stations.items() for t in row["tiplocs"]}
    operators: dict[str, dict] = {}
    stations: dict[str, dict] = {}
    pairs: dict[str, list] = {}
    for row in planner._day_rows(day):
        category = str(row["train_category"] or "").strip().upper()
        if category[:1] in {"E", "J", "P"} or not category and str(row["signalling_id"] or "")[:1] in {"0", "3", "4", "5", "6", "7", "8"}:
            continue
        try:
            locations = json.loads(row["locations_json"] or "[]")
        except ValueError:
            continue
        stops: list[tuple[str, int | None, int | None]] = []
        offset, previous = 0, None
        for item in locations if isinstance(locations, list) else []:
            if not isinstance(item, dict):
                continue
            crs = crs_of.get(str(item.get("tiploc_code") or "").strip().upper())
            arrive, depart = _clock(item.get("public_arrival")), _clock(item.get("public_departure"))
            if not crs or (arrive is None and depart is None):
                continue
            now = depart if depart is not None else arrive
            if previous is not None and now < previous - 60:
                offset += 1440          # past midnight
            previous = now
            stops.append((crs, None if arrive is None else int(arrive + offset), None if depart is None else int(depart + offset)))
        if len(stops) < 2:
            continue
        code = str(row["atoc_code"] or "").strip().upper()
        # Unknown codes stay apart ("Operator ZZ"), not one "Rail operator" heap.
        op = ATOC_OPERATOR_NAMES.get(code) or EXTRA_OPERATOR_NAMES.get(code) or (f"Operator {code}" if code else "Unknown")
        totals = operators.setdefault(op, {"services": 0, "buses": 0})
        if category in BUS_CATEGORIES:
            totals["buses"] += 1
            continue
        totals["services"] += 1
        last = len(stops) - 1
        for i, (crs, _, depart) in enumerate(stops):
            if depart is None or i == last:
                continue
            slot = stations.setdefault(crs, {}).setdefault(op, [0, depart, depart])
            slot[0] += 1
            slot[1], slot[2] = min(slot[1], depart), max(slot[2], depart)
            for j in range(i + 1, len(stops)):
                b, arrive, _ = stops[j]
                if arrive is None or b == crs or not (crs in hub_codes or b in hub_codes or (i == 0 and j == last)):
                    continue
                took = arrive - depart
                if took <= 0:
                    continue
                key = f"{op}|{crs}|{b}"
                held = pairs.get(key)
                if held is None:
                    pairs[key] = [1, took, took]
                else:
                    held[0] += 1
                    held[1] = min(held[1], took)
                    held[2] += took
    return {"day": day.isoformat(), "kind": kind_of(day), "built": datetime.now().isoformat(timespec="seconds"),
            "operators": operators, "stations": stations, "pairs": pairs}


class SnapshotStore:
    """Day summaries on the data disk, one gzip file each."""

    def __init__(self, folder: Path) -> None:
        self.folder = Path(folder)
        self._cache: dict[str, dict] = {}
        self._lock = threading.Lock()

    def _path(self, day: str) -> Path:
        return self.folder / f"{day}.json.gz"

    def days(self) -> list[str]:
        if not self.folder.exists():
            return []
        return sorted(p.name[:10] for p in self.folder.glob("????-??-??.json.gz"))

    def built_on(self, day: str) -> str | None:
        """The date a day was last summarised (from the file time)."""
        path = self._path(day)
        return datetime.fromtimestamp(path.stat().st_mtime).date().isoformat() if path.exists() else None

    def save(self, snap: dict) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self._path(snap["day"])
        temp = path.with_suffix(".tmp")
        with gzip.open(temp, "wt", encoding="utf-8") as f:
            json.dump(snap, f, separators=(",", ":"))
        temp.replace(path)
        with self._lock:
            self._cache.pop(snap["day"], None)

    def load(self, day: str) -> dict | None:
        with self._lock:
            if day in self._cache:
                return self._cache[day]
        path = self._path(day)
        if not path.exists():
            return None
        try:
            with gzip.open(path, "rt", encoding="utf-8") as f:
                snap = json.load(f)
        except (OSError, ValueError):
            return None
        with self._lock:
            if len(self._cache) >= 4:             # a day is several megabytes in memory
                self._cache.pop(next(iter(self._cache)))
            self._cache[day] = snap
        return snap

    def keep_fresh(self, planner, today, delay_seconds: float = 900, every_seconds: float = 3 * 3600) -> None:
        """Summarise today and the days ahead, once per day each; past days are left as they were."""
        def run():
            time.sleep(delay_seconds)
            while True:
                start = today()
                for n in range(SNAPSHOT_AHEAD_DAYS + 1):
                    day = start + timedelta(days=n)
                    if self.built_on(day.isoformat()) == start.isoformat():
                        continue
                    try:
                        with planner._build_slot:     # never beside a planner day build (memory)
                            snap = snapshot(planner, day)
                        if sum(o["services"] for o in snap["operators"].values()) >= MIN_SERVICES:
                            self.save(snap)
                        del snap
                    except Exception:
                        pass
                    time.sleep(5)
                time.sleep(every_seconds)
        threading.Thread(target=run, name="timetable-snapshots", daemon=True).start()


# ---- comparing either side of a change ----------------------------------
def pick_days(days: list[str], change: date, kind: str) -> tuple[list[str], list[str]]:
    """The kept days of one kind before and after a change (the four nearest each side)."""
    before = [d for d in days if d < change.isoformat() and kind_of(date.fromisoformat(d)) == kind]
    after = [d for d in days if d >= change.isoformat() and kind_of(date.fromisoformat(d)) == kind]
    return before[-4:], after[:4]


def _fullest(snaps: list[dict], operator: str) -> dict | None:
    """The day an operator ran most trains: the one least touched by engineering."""
    best = max(snaps, key=lambda s: (s["operators"].get(operator) or {}).get("services", 0), default=None)
    return best if best and (best["operators"].get(operator) or {}).get("services") else None


def _clock_text(minutes: int | None) -> str | None:
    if minutes is None:
        return None
    minutes %= 1440
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def operators_compared(before: list[dict], after: list[dict]) -> list[dict]:
    names = {op for s in before + after for op in s["operators"]}
    out = []
    for op in names:
        old, new = _fullest(before, op), _fullest(after, op)
        a = (old["operators"][op]["services"] if old else 0)
        b = (new["operators"][op]["services"] if new else 0)
        if not a and not b:
            continue
        out.append({"operator": op, "before": a, "after": b, "change": b - a,
                    "percent": round((b - a) * 100 / a, 1) if a else None,
                    "before_day": old["day"] if old else None, "after_day": new["day"] if new else None,
                    "buses_before": (old["operators"][op].get("buses", 0) if old else 0),
                    "buses_after": (new["operators"][op].get("buses", 0) if new else 0)})
    out.sort(key=lambda row: (-abs(row["change"]), row["operator"]))
    return out


def _typical(rows: list) -> list | None:
    """The middle day of several: [count, ...] lists, a day with none counting as 0 trains.

    One day of engineering closes a branch (4 trains, not 35) or sends
    trains somewhere else (8 "new" trains from St Pancras high level); the
    typical day of the four kept leaves both out.
    """
    if not rows:
        return None
    ranked = sorted(rows, key=lambda row: row[0] if row else 0)
    middle = ranked[(len(ranked) - 1) // 2]   # the lower middle: an even split leans towards "no trains"
    return middle if middle and middle[0] else None


def operator_detail(before: list[dict], after: list[dict], operator: str, names: dict[str, str] | None = None,
                    min_trains: int = 4) -> dict | None:
    """Stations and routes that gained or lost trains, and faster or slower journeys, for one operator.

    Each station and route is compared on its typical day each side, not
    on one chosen day: engineering on that one day used to show as a change.
    """
    old, new = _fullest(before, operator) or {}, _fullest(after, operator) or {}
    if not old and not new:
        return None
    names = names or {}
    name = lambda crs: names.get(crs) or crs
    before = [s for s in before if (s["operators"].get(operator) or {}).get("services")]
    after = [s for s in after if (s["operators"].get(operator) or {}).get("services")]
    stations = []
    for crs in {c for snap in before + after for c in snap["stations"]}:
        a = _typical([(snap["stations"].get(crs) or {}).get(operator) for snap in before])
        b = _typical([(snap["stations"].get(crs) or {}).get(operator) for snap in after])
        if not a and not b:
            continue
        row = {"crs": crs, "name": name(crs), "before": a[0] if a else 0, "after": b[0] if b else 0,
               "first_before": _clock_text(a[1]) if a else None, "first_after": _clock_text(b[1]) if b else None,
               "last_before": _clock_text(a[2]) if a else None, "last_after": _clock_text(b[2]) if b else None}
        row["change"] = row["after"] - row["before"]
        stations.append(row)
    stations.sort(key=lambda r: (-abs(r["change"]), r["name"]))
    prefix = operator + "|"
    routes = []
    for key in {k for snap in before + after for k in snap["pairs"] if k.startswith(prefix)}:
        a = _typical([snap["pairs"].get(key) for snap in before])
        b = _typical([snap["pairs"].get(key) for snap in after])
        if not a and not b:
            continue
        if max(a[0] if a else 0, b[0] if b else 0) < min_trains:
            continue
        _, frm, to = key.split("|")
        row = {"from": frm, "to": to, "from_name": name(frm), "to_name": name(to),
               "before": a[0] if a else 0, "after": b[0] if b else 0,
               "fastest_before": a[1] if a else None, "fastest_after": b[1] if b else None,
               "typical_before": round(a[2] / a[0]) if a else None, "typical_after": round(b[2] / b[0]) if b else None}
        row["change"] = row["after"] - row["before"]
        routes.append(row)
    routes.sort(key=lambda r: (-abs(r["change"]), -max(r["before"], r["after"])))
    faster = [r for r in routes if r["typical_before"] and r["typical_after"] and r["before"] >= min_trains and r["after"] >= min_trains]
    faster.sort(key=lambda r: r["typical_after"] - r["typical_before"])
    # The operator's own total is still its fullest day, as in the national table.
    a_total = ((old.get("operators") or {}).get(operator) or {}).get("services", 0)
    b_total = ((new.get("operators") or {}).get(operator) or {}).get("services", 0)
    return {
        "operator": operator, "before_day": old.get("day"), "after_day": new.get("day"),
        "days_before": len(before), "days_after": len(after),
        "before": a_total, "after": b_total, "change": b_total - a_total,
        "percent": round((b_total - a_total) * 100 / a_total, 1) if a_total else None,
        "stations_gained": sum(1 for s in stations if s["change"] > 0),
        "stations_lost": sum(1 for s in stations if s["change"] < 0),
        "stations": stations,
        "routes": routes,
        "new_direct": [r for r in routes if not r["before"] and r["after"]],
        "lost_direct": [r for r in routes if r["before"] and not r["after"]],
        "faster": [r for r in faster if r["typical_after"] < r["typical_before"]][:15],
        "slower": [r for r in reversed(faster) if r["typical_after"] > r["typical_before"]][:15],
    }


def delivery(operator_days: list[dict], change: date) -> dict:
    """On time and cancelled, before the change and since, from the radar's own daily record."""
    def summary(rows):
        trains = sum(r["trains"] for r in rows)
        if not trains:
            return None
        return {"days": len(rows), "trains": trains,
                "on_time": round(sum(r["on_time"] or 0 for r in rows) * 100 / trains, 1),
                "cancelled": round(sum(r["cancelled"] or 0 for r in rows) * 100 / trains, 1)}
    cut = change.isoformat()
    return {"before": summary([r for r in operator_days if r["day"] < cut][-28:]),
            "after": summary([r for r in operator_days if r["day"] >= cut])}

