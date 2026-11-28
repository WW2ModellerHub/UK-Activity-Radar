"""'7 · Bus Station' says which bus station: the destination stop's town is added."""
from datetime import datetime, timezone
from types import SimpleNamespace

from app.bus_towns import BusTowns, town_from_station, with_town
from app.collectors.bods import BODSCollector
from app.models import Vehicle


def test_station_names_give_the_town():
    assert town_from_station("Hinckley (Leics)") == "Hinckley"
    assert town_from_station("HINCKLEY (LEICS)") == "Hinckley"
    assert town_from_station("Birmingham New Street") == "Birmingham"
    assert town_from_station("Market Harborough") == "Market Harborough"


def test_generic_stops_read_town_first_and_others_town_after():
    assert with_town("Bus Station", "Hinckley") == "Hinckley Bus Station"
    assert with_town("Co-operative", "Hinckley") == "Co-operative, Hinckley"
    assert with_town("Nuneaton Bus Station", "Nuneaton") == "Nuneaton Bus Station"


def test_towns_come_from_a_nearby_station_first_then_a_paid_lookup_within_an_allowance(tmp_path):
    asked = []
    towns = BusTowns(tmp_path / "towns.json",
                     lambda lat, lon: [{"name": "Hinckley (Leics)", "lat": 52.536, "lon": -1.372}] if lat > 52.5 else [],
                     lambda lat, lon: asked.append((lat, lon)) or "Lutterworth", daily_budget=1)
    assert towns.town(52.540, -1.375) == "Hinckley"            # 0.5 km from the station: free
    assert towns.town(52.456, -1.200) == "Lutterworth"         # no station near: looked up
    assert towns.town(52.456, -1.200) == "Lutterworth" and len(asked) == 1   # remembered
    assert towns.town(52.300, -1.100) is None                  # allowance spent for today
    towns.save(force=True)
    again = BusTowns(tmp_path / "towns.json", lambda lat, lon: [], None)
    assert again.town(52.456, -1.200) == "Lutterworth"         # kept on disk


def test_live_buses_get_their_destination_town_once_per_route_and_stop():
    calls = []
    collector = BODSCollector(SimpleNamespace(), None)
    collector.destination_town = lambda v, stop=None: calls.append((v.id, stop)) or "Hinckley"
    now = datetime.now(timezone.utc)
    buses = [Vehicle(id=f"bus:{n}", type="bus", name="Bus 7", subtitle="Co-operative → Bus Station", lat=52.54, lon=-1.37,
                     route="7", operator="AMID", origin="Co-operative", destination="Bus Station", last_updated=now) for n in range(3)]
    collector.label_from_timetable(buses)
    assert [b.destination_town for b in buses] == ["Hinckley"] * 3
    assert len(calls) == 2                                          # each end looked up once for all three
    assert buses[0].subtitle == "Co-operative, Hinckley → Hinckley Bus Station"



def test_a_feed_spelling_finds_the_timetable_stop(tmp_path):
    import sqlite3
    from app.bus_timetable import BusTimetableService

    class _State:
        def set_source(self, _s):
            pass
    service = BusTimetableService(tmp_path, _State())
    with sqlite3.connect(service._db("east_midlands")) as con:
        con.executescript("""
            CREATE TABLE stops(stop_id TEXT PRIMARY KEY,stop_code TEXT,name TEXT,lat REAL,lon REAL);
            CREATE TABLE routes(route_id TEXT PRIMARY KEY,agency_id TEXT,short_name TEXT,long_name TEXT);
            CREATE TABLE trips(trip_id TEXT PRIMARY KEY,route_id TEXT,service_id TEXT,headsign TEXT,direction_id TEXT);
            CREATE TABLE stop_times(stop_id TEXT,trip_id TEXT,arrival_time TEXT,departure_time TEXT,stop_sequence INTEGER);
            INSERT INTO routes VALUES('r','a','7','');
            INSERT INTO trips VALUES('t','r','d','','0');
            INSERT INTO stops VALUES('s1','','Co-operative Store',52.52,-1.46);
            INSERT INTO stop_times VALUES('s1','t','07:00:00','07:00:00',1);
        """)
    bus = SimpleNamespace(lat=52.52, lon=-1.47, route="7")
    assert service.stop_position(bus, "Co operative Store") == (52.52, -1.46)
    assert service.stop_position(bus, "Bus Station") is None


def test_publishing_buses_never_waits_for_lookups():
    import time as _time
    collector = BODSCollector(SimpleNamespace(), None)
    collector.destination_town = lambda v, stop=None: _time.sleep(5) or "Hinckley"
    now = datetime.now(timezone.utc)
    bus = Vehicle(id="bus:1", type="bus", name="Bus 7", subtitle="Co-operative → Bus Station", lat=52.54, lon=-1.37,
                  route="7", operator="AMID", origin="Co-operative", destination="Bus Station", last_updated=now)
    started = _time.monotonic()
    collector.label_from_timetable([bus], lookups=False)
    assert _time.monotonic() - started < 0.5 and bus.destination_town is None
    collector._towns_by_destination[("AMID", "7", "bus station", 53, -1)] = "Hinckley"   # learnt in the background
    collector.label_from_timetable([bus], lookups=False)
    assert bus.destination_town == "Hinckley"
