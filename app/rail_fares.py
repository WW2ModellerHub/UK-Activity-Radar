"""Walk-up rail fares from the official fares data (RJFAF, Rail Delivery Group).

The supplied distribution (sources/rail_fares/RJFAF952.zip) is read once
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

from .db import connect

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
ADVANCE = ("Advance Single", 20)        # one booked train; the cheapest standard Advance
SCHEMA_VERSION = "2"
PROCESS_STARTED = __import__("time").time()

# Railcards offered, and the child fare. Discounts come from the data: each
# railcard's status (RLC), the discount for a ticket's category (DIS) and any
# minimum fare (RCM).
RAILCARDS = {
    "YNG": "16-25 Railcard", "TST": "26-30 Railcard", "SRN": "Senior Railcard",
    "2TR": "Two Together Railcard", "FAM": "Family & Friends Railcard", "DIS": "Disabled Persons Railcard",
    "VET": "Veterans Railcard", "HMF": "HM Forces Railcard", "NEW": "Network Railcard",
    "CHILD": "Child (5 to 15)",
}
CHILD_STATUS = "001"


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
    con = connect(tmp)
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
    con.executescript("""
        CREATE TABLE tickets(code TEXT PRIMARY KEY, name TEXT, ord INTEGER, category TEXT);
        CREATE TABLE railcards(code TEXT, status TEXT, starts TEXT, ends TEXT);
        CREATE TABLE discounts(status TEXT, category TEXT, allowed INTEGER, tenths INTEGER, ends TEXT);
        CREATE TABLE minimums(railcard TEXT, ticket TEXT, starts TEXT, ends TEXT, pence INTEGER);
    """)
    kept = 0
    with zipfile.ZipFile(zip_path) as archive:
        # Ticket types: the walk-up ones shown, and every standard-class Advance single.
        wanted: dict[str, tuple] = {}
        for line in _lines(archive, "TTY.TXT"):
            if len(line) < 46 or line[0] != "R":
                continue
            code, description = line[1:4], line[28:43].strip()
            category = line.rstrip()[-2:]
            if code in TICKETS:
                wanted[code] = (*TICKETS[code], category)
            elif description == "ADVANCE" and line[43:44] == "2" and line[44:45] == "S" and _day(line[4:12]) >= datetime.now().strftime("%Y%m%d"):
                wanted[code] = (*ADVANCE, category)
        con.executemany("INSERT OR REPLACE INTO tickets VALUES(?,?,?,?)", ((c, n, o, cat) for c, (n, o, cat) in wanted.items()))
        for line in _lines(archive, "RLC.TXT"):
            # ... PHYSICAL_CARD(1) CAPRI_TYPE(3) ADULT_STATUS(3) CHILD_STATUS(3) AA_STATUS(3), at the end.
            if len(line) >= 121 and line[:3] in RAILCARDS:
                con.execute("INSERT INTO railcards VALUES(?,?,?,?)", (line[:3], line[118:121], _day(line[11:19]), _day(line[3:11])))
        for line in _lines(archive, "DIS.TXT"):
            if line[:1] == "D" and len(line) >= 18:
                con.execute("INSERT INTO discounts VALUES(?,?,?,?,?)",
                            (line[1:4], line[12:14], int(line[14:15] != "X"), int(line[15:18] or 0), _day(line[4:12])))
        for line in _lines(archive, "RCM.TXT"):
            if len(line) >= 30 and line[:3] in RAILCARDS:
                con.execute("INSERT INTO minimums VALUES(?,?,?,?,?)", (line[:3], line[3:6], _day(line[14:22]), _day(line[6:14]), int(line[22:30])))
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
            elif kind == "T" and line[9:12] in wanted:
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
        CREATE INDEX minimums_rt ON minimums(railcard, ticket);
    """)
    kept = con.execute("SELECT COUNT(*) FROM fares").fetchone()[0]
    con.execute("INSERT INTO meta VALUES('schema', ?)", (SCHEMA_VERSION,))
    con.execute("INSERT INTO meta VALUES('source', ?)", (zip_path.name,))
    con.commit()
    con.execute("VACUUM")
    con.close()
    tmp.replace(db_path)
    return kept


_WORDS = {"VIA", "AND", "NOT", "ANY", "ONLY", "OR", "THE", "OF", "TO", "ON"}


def route_title(name: str) -> str:
    """'XC ONLY' -> 'XC Only', 'LNR & WMR ONLY' -> 'LNR & WMR Only', 'NOT VIA BIRMINGHAM' -> 'Not Via Birmingham'."""
    def word(w: str) -> str:
        if "&" in w or (len(w) <= 3 and w.isalpha() and w not in _WORDS):
            return w                           # operator codes: XC, LNR, GWR
        return w.capitalize()
    return " ".join(word(w) for w in name.split())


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
            with connect(self.db_path) as con:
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
            self.clean_leftovers()
            try:
                build(self.zip_path, self.db_path)
                self.error = None
            except Exception as exc:          # a broken distribution must not stop the site
                self.error = f"{type(exc).__name__}: {exc}"
            finally:
                with self._lock:
                    self._building = False
        threading.Thread(target=run, name="rail-fares", daemon=True).start()

    def clean_leftovers(self, before: float | None = None) -> int:
        """Remove half-built databases left by builds a restart cut short.

        Only files last written before this process started: a build under
        way now is never touched (a restarted container often has the same
        process id again, so the id in the name cannot tell them apart).
        """
        before = PROCESS_STARTED if before is None else before
        removed = 0
        for path in self.db_path.parent.glob(f"{self.db_path.name}.*.building"):
            try:
                if path.stat().st_mtime >= before:
                    continue
                path.unlink()
                removed += 1
            except OSError:
                pass
        return removed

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

    @staticmethod
    def _status(con: sqlite3.Connection, railcard: str | None, today: str) -> str | None:
        if not railcard:
            return None
        if railcard == "CHILD":
            return CHILD_STATUS
        row = con.execute("SELECT status FROM railcards WHERE code=? AND starts<=? AND ends>=? AND status GLOB '[0-9][0-9][0-9]'",
                          (railcard, today, today)).fetchone()
        return row[0] if row else None

    def between(self, from_crs: str, to_crs: str, on: date | None = None, railcard: str | None = None) -> list[dict]:
        """[{"name", "pence", "route", "advance"?, "railcard_pence"?, "railcard_minimum"?}] cheapest per ticket; [] if unknown.

        With a railcard (or "CHILD"), each ticket also carries its price with
        it: the data's discount for that ticket, rounded down to 5p, and the
        railcard's minimum fare for the ticket when that is higher (it applies
        at some times only). A ticket the railcard does not discount keeps no
        railcard price.
        """
        if not self.ready():
            self.ensure()                      # first use after a start-up that skipped it
            return []
        if not from_crs or not to_crs or from_crs == to_crs:
            return []
        today = (on or datetime.now().date()).strftime("%Y%m%d")
        with connect(self.db_path) as con:
            origins, dests = self._codes(con, from_crs, today), self._codes(con, to_crs, today)
            if not origins or not dests:
                return []
            o, d = ",".join("?" for _ in origins), ",".join("?" for _ in dests)
            rows = con.execute(f"""
                SELECT fa.ticket, fa.pence, f.route, t.name, t.ord, t.category FROM flows f
                JOIN fares fa ON fa.flow=f.id JOIN tickets t ON t.code=fa.ticket
                WHERE f.starts<=? AND f.ends>=? AND (
                      (f.origin IN ({o}) AND f.dest IN ({d}))
                   OR (f.reversible=1 AND f.origin IN ({d}) AND f.dest IN ({o})))""",
                (today, today, *origins, *dests, *dests, *origins)).fetchall()
            names = dict(con.execute("SELECT code, name FROM routes"))
            status = self._status(con, railcard, today)
            discounts = {cat: (allowed, tenths) for cat, allowed, tenths in con.execute(
                "SELECT category, allowed, tenths FROM discounts WHERE status=? AND ends>=?", (status, today))} if status else {}
            minimums = {ticket: pence for ticket, pence in con.execute(
                "SELECT ticket, pence FROM minimums WHERE railcard=? AND starts<=? AND ends>=?", (railcard, today, today))} if status else {}

        def with_card(ticket: str, category: str, pence: int) -> tuple[int | None, int | None]:
            if not status:
                return None, None
            allowed, tenths = discounts.get(category, (0, 0))
            if not allowed:
                return None, None
            price = pence * (1000 - tenths) // 1000 // 5 * 5        # discounted, rounded down to 5p
            # A railcard minimum fare only applies at some times (a 16-25 card
            # before 10am on weekdays), so it is shown beside the price, not in it.
            minimum = minimums.get(ticket)
            return price, (minimum if minimum and price < minimum else None)

        best: dict[str, dict] = {}
        for ticket, pence, route, name, order, category in rows:
            if pence <= 0:
                continue
            card, minimum = with_card(ticket, category, pence)
            row = {"name": name, "pence": pence, "route": route, "order": order}
            if card is not None:
                row["railcard_pence"] = card
                if minimum:
                    row["railcard_minimum"] = minimum
            if name not in best or pence < best[name]["pence"]:
                best[name] = row
        out = []
        for row in sorted(best.values(), key=lambda r: r["order"]):
            route_name = (names.get(row.pop("route")) or "").strip()
            order = row.pop("order")
            row["route"] = None if route_name in {"", ".", "ANY PERMITTED"} else route_title(route_name)
            if order == ADVANCE[1]:
                row["advance"] = True
            out.append({k: row[k] for k in ("name", "pence", "route", "advance", "railcard_pence", "railcard_minimum") if k in row})
        return out


def cheapest_single(fares: list[dict]) -> dict | None:
    """The cheapest walk-up single (Anytime, Off-Peak or Super Off-Peak; not Advance), with its railcard price."""
    singles = [f for f in fares if not f.get("advance") and "Single" in f["name"]]
    if not singles:
        return None
    pay = lambda f: f.get("railcard_pence", f["pence"])
    best = min(singles, key=pay)
    return {k: best[k] for k in ("name", "pence", "railcard_pence") if k in best}
