"""Walk-up rail fares from the official fares data (RJFAF, Rail Delivery Group).

The supplied distribution (data/rail_fares_archive/RJFAF952.zip) is read once
into a small SQLite file holding only what a traveller is shown: adult,
standard class, walk-up tickets (Anytime, Off-Peak and Super Off-Peak,
singles and returns, day and open). A price for two stations is the cheapest
current flow for each ticket between any of the codes each station prices
as: itself, its fare group (London Terminals), the station groups it belongs
to and the clusters those are in.

Files used (RSPS5045 layout, fixed width):
* FFL: "RF" flows (origin, destination, route, direction, dates, id) and
  "RT" fares (flow id, ticket code, pence, restriction).
* LOC: "RL" locations (NLC, CRS, fare group) and "RM" group members.
* FSC: clusters of locations.
* RTE: "RR" route names ("NOT VIA LONDON").

Fares are not inventable: a pair with no flow shows no price.
"""
from __future__ import annotations

import io
import os
import sqlite3
import threading
import zipfile
from datetime import date, datetime
from pathlib import Path

# Adult walk-up tickets shown, and how they are named and ordered.
TICKETS = {
    "SDS": ("Anytime Day Single", 1), "SOS": ("Anytime Single", 2),
    "SDR": ("Anytime Day Return", 3), "SOR": ("Anytime Return", 4),
    "CDS": ("Off-Peak Day Single", 5), "SVS": ("Off-Peak Single", 6),
    "CDR": ("Off-Peak Day Return", 7), "SVR": ("Off-Peak Return", 8),
    "SSS": ("Super Off-Peak Single", 9), "OPS": ("Super Off-Peak Single", 9), "CBB": ("Super Off-Peak Single", 9),
    "CBA": ("Super Off-Peak Day Return", 10),
    "SSR": ("Super Off-Peak Return", 11), "OPR": ("Super Off-Peak Return", 11),
}
SCHEMA_VERSION = "1"


def _day(text: str) -> str:
    """DDMMYYYY -> YYYYMMDD (sorts and compares as text)."""
    return text[4:8] + text[2:4] + text[0:2]


def _lines(archive: zipfile.ZipFile, suffix: str):
    name = next((n for n in archive.namelist() if n.upper().endswith(suffix)), None)
    if name is None:
        return
    with archive.open(name) as raw:
        for line in io.TextIOWrapper(raw, encoding="latin-1", newline=""):
            if line and line[0] != "/":
                yield line.rstrip("\r\n")


def build(zip_path: Path, db_path: Path) -> int:
    """Read the fares distribution into db_path. Returns the number of fares kept."""
    # Each build writes its own file, so two builds never trip over each other.
    tmp = db_path.with_name(f"{db_path.name}.{os.getpid()}.{threading.get_ident()}.building")
    tmp.unlink(missing_ok=True)
    con = sqlite3.connect(tmp)
    con.executescript("""
        PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;
        CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE locations(nlc TEXT, crs TEXT, fare_group TEXT, starts TEXT, ends TEXT);
        CREATE TABLE members(group_nlc TEXT, crs TEXT, ends TEXT);
        CREATE TABLE clusters(cluster TEXT, nlc TEXT, starts TEXT, ends TEXT);
        CREATE TABLE routes(code TEXT PRIMARY KEY, name TEXT);
        CREATE TABLE flows(id INTEGER PRIMARY KEY, origin TEXT, dest TEXT, route TEXT, reversible INTEGER, starts TEXT, ends TEXT);
        CREATE TABLE fares(flow INTEGER, ticket TEXT, pence INTEGER, restriction TEXT);
    """)
    kept = 0
    with zipfile.ZipFile(zip_path) as archive:
        rows = []
        for line in _lines(archive, "LOC.TXT"):
            if line[:2] == "RL" and len(line) >= 72:
                crs = line[56:59].strip()
                if crs:
                    rows.append((line[36:40], crs, line[69:75].strip() or line[36:40], _day(line[17:25]), _day(line[9:17])))
            elif line[:2] == "RM" and len(line) >= 28:
                rows_m = (line[4:8], line[24:27].strip(), _day(line[9:17]))
                if rows_m[1]:
                    con.execute("INSERT INTO members VALUES(?,?,?)", rows_m)
        con.executemany("INSERT INTO locations VALUES(?,?,?,?,?)", rows)
        con.executemany("INSERT INTO clusters VALUES(?,?,?,?)",
                        ((l[1:5], l[5:9], _day(l[17:25]), _day(l[9:17])) for l in _lines(archive, "FSC.TXT") if len(l) >= 25))
        con.executemany("INSERT OR REPLACE INTO routes VALUES(?,?)",
                        ((l[2:7], (l[47:82].strip() or l[31:47].strip())) for l in _lines(archive, "RTE.TXT") if l[:2] == "RR" and len(l) >= 47))
        batch_flows, batch_fares = [], []
        for line in _lines(archive, "FFL.TXT"):
            kind = line[1:2]
            if kind == "F":
                # Adult (status 000), actual fares (usage A).
                if line[15:18] == "000" and line[18:19] == "A":
                    batch_flows.append((int(line[42:49]), line[2:6], line[6:10], line[10:15], int(line[19:20] == "R"),
                                        _day(line[28:36]), _day(line[20:28])))
            elif kind == "T" and line[9:12] in TICKETS:
                batch_fares.append((int(line[2:9]), line[9:12], int(line[12:20]), line[20:22].strip()))
            if len(batch_flows) >= 50000:
                con.executemany("INSERT OR IGNORE INTO flows VALUES(?,?,?,?,?,?,?)", batch_flows)
                batch_flows = []
            if len(batch_fares) >= 50000:
                con.executemany("INSERT INTO fares VALUES(?,?,?,?)", batch_fares)
                kept += len(batch_fares)
                batch_fares = []
        con.executemany("INSERT OR IGNORE INTO flows VALUES(?,?,?,?,?,?,?)", batch_flows)
        con.executemany("INSERT INTO fares VALUES(?,?,?,?)", batch_fares)
        kept += len(batch_fares)
    # Fares whose flow is not adult walk-up are not needed.
    con.executescript("""
        DELETE FROM fares WHERE flow NOT IN (SELECT id FROM flows);
        DELETE FROM flows WHERE id NOT IN (SELECT DISTINCT flow FROM fares);
        CREATE INDEX flows_od ON flows(origin, dest);
        CREATE INDEX flows_do ON flows(dest, origin);
        CREATE INDEX fares_flow ON fares(flow);
        CREATE INDEX locations_crs ON locations(crs);
        CREATE INDEX members_crs ON members(crs);
        CREATE INDEX clusters_nlc ON clusters(nlc);
    """)
    kept = con.execute("SELECT COUNT(*) FROM fares").fetchone()[0]
    con.execute("INSERT INTO meta VALUES('schema', ?)", (SCHEMA_VERSION,))
    con.execute("INSERT INTO meta VALUES('source', ?)", (zip_path.name,))
    con.commit()
    con.execute("VACUUM")
    con.close()
    tmp.replace(db_path)
    return kept


class RailFares:
    """Fares between stations, from a built database (made in the background on first use)."""

    def __init__(self, zip_path: Path, db_path: Path) -> None:
        self.zip_path, self.db_path = Path(zip_path), Path(db_path)
        self._lock = threading.Lock()
        self._building = False
        self.error: str | None = None

    def status(self) -> dict:
        return {"archive": self.zip_path.name if self.zip_path.exists() else None, "ready": self.ready(),
                "building": self._building, "error": self.error}

    def ready(self) -> bool:
        if not self.db_path.exists():
            return False
        try:
            with sqlite3.connect(self.db_path) as con:
                meta = dict(con.execute("SELECT key, value FROM meta"))
            return meta.get("schema") == SCHEMA_VERSION and meta.get("source") == self.zip_path.name
        except sqlite3.Error:
            return False

    def ensure(self, delay_seconds: float = 0) -> None:
        """Build the database in the background if it is missing or from another distribution."""
        with self._lock:
            if self._building or not self.zip_path.exists() or self.ready():
                return
            self._building = True

        def run():
            import time
            time.sleep(delay_seconds)
            try:
                build(self.zip_path, self.db_path)
                self.error = None
            except Exception as exc:          # a broken distribution must not stop the site
                self.error = f"{type(exc).__name__}: {exc}"
            finally:
                with self._lock:
                    self._building = False
        threading.Thread(target=run, name="rail-fares", daemon=True).start()

    @staticmethod
    def _codes(con: sqlite3.Connection, crs: str, today: str) -> set[str]:
        """Every code a station prices as: its own NLC, its fare group, its groups, and their clusters."""
        codes: set[str] = set()
        for nlc, group in con.execute(
                "SELECT nlc, fare_group FROM locations WHERE crs=? AND starts<=? AND ends>=?", (crs, today, today)):
            codes.update({nlc, group})
        codes.update(row[0] for row in con.execute("SELECT group_nlc FROM members WHERE crs=? AND ends>=?", (crs, today)))
        if codes:
            marks = ",".join("?" for _ in codes)
            codes.update(row[0] for row in con.execute(
                f"SELECT cluster FROM clusters WHERE nlc IN ({marks}) AND starts<=? AND ends>=?", (*codes, today, today)))
        return codes

    def between(self, from_crs: str, to_crs: str, on: date | None = None) -> list[dict]:
        """[{"ticket", "name", "pence", "route"}] cheapest per ticket, in a sensible order; [] if unknown."""
        if not self.ready():
            self.ensure()                      # first use after a start-up that skipped it
            return []
        if not from_crs or not to_crs or from_crs == to_crs:
            return []
        today = (on or datetime.now().date()).strftime("%Y%m%d")
        with sqlite3.connect(self.db_path) as con:
            origins, dests = self._codes(con, from_crs, today), self._codes(con, to_crs, today)
            if not origins or not dests:
                return []
            o, d = ",".join("?" for _ in origins), ",".join("?" for _ in dests)
            rows = con.execute(f"""
                SELECT fa.ticket, fa.pence, f.route FROM flows f JOIN fares fa ON fa.flow=f.id
                WHERE f.starts<=? AND f.ends>=? AND (
                      (f.origin IN ({o}) AND f.dest IN ({d}))
                   OR (f.reversible=1 AND f.origin IN ({d}) AND f.dest IN ({o})))""",
                (today, today, *origins, *dests, *dests, *origins)).fetchall()
            names = dict(con.execute("SELECT code, name FROM routes"))
        best: dict[str, tuple] = {}
        for ticket, pence, route in rows:
            name, order = TICKETS[ticket]
            if pence <= 0:
                continue
            if name not in best or pence < best[name][1]:
                best[name] = (order, pence, route)
        out = []
        for name, (order, pence, route) in sorted(best.items(), key=lambda item: item[1][0]):
            route_name = (names.get(route) or "").strip()
            out.append({"name": name, "pence": pence,
                        "route": None if route_name in {"", ".", "ANY PERMITTED"} else route_name.title()})
        return out
