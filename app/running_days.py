"""Which schedule of each train runs on a day.

The national timetable holds several versions of most trains: a permanent one,
overlays, short-notice ones and cancellations, about 750,000 rows for some
45,000 trains a day. Every question ("which 2K01 is this?", "what calls at
Birmingham today?") used to read all the versions, whole, to find the one that
applies: up to 8 seconds a lookup on the live server, which starved the train
feed, the station boards and the route pages alike.

It is worked out once a day for every train instead and kept beside the
timetable: ``running_days`` (day, schedule) and ``station_calls`` (place,
schedule). A short-notice change (VSTP) updates its own train's rows in the
same transaction, and both tables survive a restart.
"""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Iterator
from datetime import date, timedelta
from functools import lru_cache
from itertools import groupby
from operator import itemgetter

TABLES = """
CREATE TABLE IF NOT EXISTS running_days(
    day TEXT NOT NULL, schedule_id INTEGER NOT NULL, PRIMARY KEY(day,schedule_id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS station_calls(
    tiploc TEXT NOT NULL, schedule_id INTEGER NOT NULL, at INTEGER NOT NULL,
    PRIMARY KEY(tiploc,schedule_id,at)) WITHOUT ROWID;
"""
# Everything ``choose`` needs, in one index: the timetable itself is not read.
VERSIONS_INDEX = """CREATE INDEX IF NOT EXISTS idx_sched_versions
    ON schedules(train_uid,start_date,end_date,days_runs,stp_indicator,source)"""
VERSIONS = "id,train_uid,start_date,end_date,days_runs,stp_indicator,source"
ACTIVE = "(start_date IS NULL OR start_date='' OR start_date<=?) AND (end_date IS NULL OR end_date='' OR end_date>=?)"
_HELD = "running:"
_STP = {"C": 0, "N": 1, "O": 2, "P": 3, "": 3}
UNTIMED = -1
STAND = 20          # minutes; a longer stop is kept under both its times


def wanted_days(today: date) -> list[date]:
    """Yesterday (trains still running past midnight) to the day after tomorrow,
    so that a new day is there before it starts."""
    return [today + timedelta(days=offset) for offset in (-1, 0, 1, 2)]


def choose(versions: Iterable, days: list[date]) -> dict[date, list[int]]:
    """The schedule that applies to each train on each of ``days``, from ``VERSIONS`` rows in train order.

    A cancellation beats a short-notice train, which beats an overlay, which
    beats the permanent schedule; within a kind VSTP wins, then the latest
    start. Trains cancelled that day are left out.
    """
    chosen: dict[date, list[int]] = {day: [] for day in days}
    looked = [(day.isoformat(), day.weekday(), chosen[day]) for day in days]
    for _uid, group in groupby(versions, key=itemgetter(1)):
        train = [(str(start or ""), end, str(runs or "").strip(), _STP.get(str(stp or "").strip().upper(), 4),
                  source != "VSTP", int(schedule_id)) for schedule_id, _uid, start, end, runs, stp, source in group]
        for day, weekday, ids in looked:
            best = None
            for start, end, runs, kind, booked, schedule_id in train:
                if start > day or (end and end < day) or (runs and (len(runs) != 7 or runs[weekday] != "1")):
                    continue
                if best is None or (kind, booked) < best[:2] or ((kind, booked) == best[:2] and (start, schedule_id) > best[2:]):
                    best = (kind, booked, start, schedule_id)
            if best is not None and best[0]:
                ids.append(best[3])
    return chosen


@lru_cache(maxsize=8192)
def clock_minutes(value) -> float | None:
    """Minutes after midnight of a timetable clock: "0915", "09:15" or "0915H" (and a half)."""
    raw = str(value or "").strip().upper().replace(":", "")
    half = raw.endswith("H")
    raw = raw.removesuffix("H").rjust(4, "0") if len(raw) > 2 else ""
    if len(raw) != 4 or not raw.isdigit():
        return None
    hour, minute = int(raw[:2]), int(raw[2:])
    if hour > 23 or minute > 59:
        return None
    return hour * 60 + minute + (0.5 if half else 0)


def call_minutes(locations_json) -> set[tuple[str, int]]:
    """(place, minutes after the midnight the train's day starts with) for every place it calls at or passes."""
    calls: set[tuple[str, int]] = set()
    days = 0
    previous = None
    for item in _loads(locations_json):
        if not isinstance(item, dict):
            continue
        at: list[int] = []
        for kind in ("arrival", "pass", "departure"):
            minutes = clock_minutes(item.get(kind) or item.get(f"scheduled_{kind}") or item.get(f"public_{kind}"))
            if minutes is None:
                continue
            if previous is not None and minutes < previous:
                days += 1
            previous = minutes
            at.append(days * 1440 + int(minutes))
        place = str(item.get("tiploc_code") or "").strip().upper()
        if place:
            calls.add((place, at[-1] if at else UNTIMED))
            if at and at[-1] - at[0] > STAND:
                calls.add((place, at[0]))
    return calls


def _loads(text) -> list:
    try:
        value = json.loads(text or "[]")
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []


def is_held(conn: sqlite3.Connection, day: date) -> bool:
    return conn.execute("SELECT 1 FROM meta WHERE key=?", (_HELD + day.isoformat(),)).fetchone() is not None


def held_days(conn: sqlite3.Connection) -> list[date]:
    return [date.fromisoformat(row[0][len(_HELD):]) for row in
            conn.execute("SELECT key FROM meta WHERE key LIKE ?", (_HELD + "%",)).fetchall()]


def _chunks(items: list, size: int = 500) -> Iterator[list]:
    for start in range(0, len(items), size):
        yield items[start:start + size]


def _marks(items) -> str:
    return ",".join("?" for _ in items)


def _scan(conn: sqlite3.Connection) -> str:
    """The whole timetable in train order. A timetable from before the index is read
    through once and sorted: following an older index would fetch every row out of order."""
    indexed = conn.execute("SELECT 1 FROM sqlite_master WHERE name='idx_sched_versions'").fetchone()
    return f"SELECT {VERSIONS} FROM schedules {'INDEXED BY idx_sched_versions' if indexed else 'NOT INDEXED'} WHERE {ACTIVE} ORDER BY train_uid"


def _add_calls(conn: sqlite3.Connection, schedule_ids: list[int]) -> None:
    found = conn.execute(f"SELECT id,locations_json FROM schedules WHERE id IN ({_marks(schedule_ids)})", schedule_ids)
    conn.executemany("INSERT OR IGNORE INTO station_calls VALUES(?,?,?)",
                     [(place, row[0], at) for row in found for place, at in call_minutes(row[1])])


def build(conn: sqlite3.Connection, today: date, changed: set[str] | None = None) -> int:
    """Work out the days around ``today`` that are not held yet; how many were.

    ``changed`` collects the UIDs written by VSTP while this runs, which are
    then looked at again. Written in small transactions: the live feed writes
    to the same file.
    """
    wanted, held = wanted_days(today), held_days(conn)
    missing = [day for day in wanted if day not in held]
    if missing:
        chosen = choose(conn.execute(_scan(conn), (missing[-1].isoformat(), missing[0].isoformat())), missing)
        known = {row[0] for row in conn.execute("SELECT schedule_id FROM running_days")}
        for chunk in _chunks(sorted({sid for ids in chosen.values() for sid in ids} - known)):
            _add_calls(conn, chunk)
            conn.commit()
        for day, ids in chosen.items():
            conn.executemany("INSERT OR IGNORE INTO running_days VALUES(?,?)", ((day.isoformat(), sid) for sid in ids))
            conn.execute("INSERT OR REPLACE INTO meta(key,value) VALUES(?,?)", (_HELD + day.isoformat(), str(len(ids))))
        for uid in list(changed or ()):
            refresh(conn, uid)
    for day in held:
        if day < wanted[0]:
            conn.execute("DELETE FROM running_days WHERE day=?", (day.isoformat(),))
            conn.execute("DELETE FROM meta WHERE key=?", (_HELD + day.isoformat(),))
    conn.commit()
    return len(missing)


def forget(conn: sqlite3.Connection, schedule_ids: list[int]) -> None:
    """Drop schedules about to be deleted (SQLite can give their ids to new rows)."""
    days = held_days(conn)
    for schedule_id in schedule_ids:
        row = conn.execute("SELECT locations_json FROM schedules WHERE id=?", (schedule_id,)).fetchone()
        conn.executemany("DELETE FROM station_calls WHERE tiploc=? AND schedule_id=? AND at=?",
                         [(place, schedule_id, at) for place, at in call_minutes(row[0] if row else None)])
        conn.executemany("DELETE FROM running_days WHERE day=? AND schedule_id=?", [(day.isoformat(), schedule_id) for day in days])


def refresh(conn: sqlite3.Connection, uid: str) -> None:
    """Choose again for one train, after one of its schedules was written or deleted."""
    days = held_days(conn)
    if not days:
        return
    versions = conn.execute(f"SELECT {VERSIONS} FROM schedules WHERE train_uid=?", (uid,)).fetchall()
    for day, ids in choose(versions, days).items():
        text = day.isoformat()
        conn.executemany("DELETE FROM running_days WHERE day=? AND schedule_id=?", [(text, row[0]) for row in versions])
        conn.executemany("INSERT INTO running_days VALUES(?,?)", [(text, sid) for sid in ids])
        if ids:
            _add_calls(conn, ids)


def rows(conn: sqlite3.Connection, day: date, *, uids: Iterable[str] | None = None, headcode: str = "",
         tiplocs: Iterable[str] | None = None, between: tuple[int, int] | None = None, columns: str = "s.*") -> Iterator:
    """The schedules that run on ``day``: of these trains, with this headcode, calling at any of these places.

    ``between`` (minutes after the day's midnight) skips trains that call at
    ``tiplocs`` at other times; a day not held ignores it.
    """
    text, held = day.isoformat(), is_held(conn, day)
    places = sorted(tiplocs) if tiplocs is not None else None
    coded = "UPPER(TRIM(s.signalling_id))=?"
    calling, called = "", []
    if places is not None and held:
        calling, called = f"tiploc IN ({_marks(places)})", list(places)
        if between is not None:
            calling += f" AND (at BETWEEN ? AND ? OR at={UNTIMED})"
            called += [between[0] - STAND - 1, between[1] + STAND + 1]
    if uids is not None:
        lists = [(f"SELECT id FROM schedules WHERE train_uid IN ({_marks(chunk)})", chunk) for chunk in _chunks(sorted(uids))]
    elif headcode:
        # Every version that has it; the one that runs may not (an overlay can change it).
        lists = [("SELECT id FROM schedules AS s WHERE " + coded, [headcode])]
    elif calling:
        lists, calling, called = [(f"SELECT DISTINCT schedule_id AS id FROM station_calls WHERE {calling}", called)], "", []
    else:
        lists = [("SELECT schedule_id AS id FROM running_days WHERE day=?", [text])]
    if not held:
        yield from _worked_out(conn, day, uids, headcode, places, columns)
        return
    also = f" AND EXISTS(SELECT 1 FROM station_calls WHERE schedule_id=x.id AND {calling})" if calling else ""
    for ids, values in lists:
        yield from conn.execute(
            f"""SELECT {columns} FROM ({ids}) AS x CROSS JOIN running_days AS r ON r.day=? AND r.schedule_id=x.id{also}
                CROSS JOIN schedules AS s ON s.id=x.id{" WHERE " + coded if headcode else ""}""",
            (*values, text, *called, *([headcode] if headcode else [])))


def _worked_out(conn: sqlite3.Connection, day: date, uids, headcode: str, places: list[str] | None, columns: str) -> Iterator:
    """The same for a day not held (further ahead): decided from every version of the trains asked for."""
    text = day.isoformat()
    if headcode:
        with_code = {row[0] for row in conn.execute(
            f"SELECT DISTINCT train_uid FROM schedules WHERE UPPER(TRIM(signalling_id))=? AND {ACTIVE}", (headcode, text, text))}
        uids = with_code if uids is None else with_code.intersection(uids)
    if uids is None:
        ids = choose(conn.execute(_scan(conn), (text, text)), [day])[day]
    else:
        ids = [sid for chunk in _chunks(sorted(uids)) for sid in choose(conn.execute(
            f"SELECT {VERSIONS} FROM schedules WHERE train_uid IN ({_marks(chunk)}) AND {ACTIVE} ORDER BY train_uid",
            (*chunk, text, text)), [day])[day]]
    if places is not None:
        wanted = set(places)
        ids = [row[0] for chunk in _chunks(ids) for row in conn.execute(
            f"SELECT id,locations_json FROM schedules WHERE id IN ({_marks(chunk)})", chunk)
            if any(place in wanted for place, _at in call_minutes(row[1]))]
    for chunk in _chunks(ids):
        yield from conn.execute(
            f"SELECT {columns} FROM schedules AS s WHERE s.id IN ({_marks(chunk)})"
            + (" AND UPPER(TRIM(s.signalling_id))=?" if headcode else ""), (*chunk, *([headcode] if headcode else [])))
