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
    collector.destination_town = lambda v: calls.append(v.id) or "Hinckley"
    now = datetime.now(timezone.utc)
    buses = [Vehicle(id=f"bus:{n}", type="bus", name="Bus 7", subtitle="Co-operative → Bus Station", lat=52.54, lon=-1.37,
                     route="7", operator="AMID", origin="Co-operative", destination="Bus Station", last_updated=now) for n in range(3)]
    collector.label_from_timetable(buses)
    assert [b.destination_town for b in buses] == ["Hinckley"] * 3 and len(calls) == 1
    assert buses[0].subtitle == "Co-operative → Hinckley Bus Station"
