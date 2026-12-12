"""Towns and streets from OpenStreetMap, built by the real road-graph build
script from a small made-up map."""

import importlib.util
from pathlib import Path
from types import SimpleNamespace

from app.osm_places import OsmPlaces, search_key

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("build_road_graph", ROOT / "scripts" / "build_road_graph.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


def _pt(lat, lon, ref=0):
    return SimpleNamespace(ref=ref, lat=lat, lon=lon)


def _place(name, kind, lat, lon):
    return SimpleNamespace(tags={"name": name, "place": kind}, location=SimpleNamespace(lat=lat, lon=lon))


def _build(tmp_path) -> OsmPlaces:
    ways = builder.Ways()
    # A city (Bigton) and, 8 km east, a village (Smallby) with a hamlet nearby.
    ways.add_node(_place("Bigton", "city", 52.60, -1.10))
    ways.add_node(_place("Smallby", "village", 52.60, -0.98))
    ways.add_node(_place("Tinyhurst", "hamlet", 52.62, -0.98))
    ways.add_node(SimpleNamespace(tags={"name": "Bigton Royal Infirmary", "amenity": "hospital"},
                                  location=SimpleNamespace(lat=52.61, lon=-1.11)))
    ways.add_node(SimpleNamespace(tags={"shop": "bakery", "name": "Buns"}, location=SimpleNamespace(lat=52.6, lon=-1.1)))
    # Castle Street in both; Mill Lane only in Smallby; a stadium drawn as an outline.
    ways.add(SimpleNamespace(nodes=[_pt(52.600, -1.100, 1), _pt(52.601, -1.099, 2)],
                             tags={"highway": "residential", "name": "Castle Street"}))
    ways.add(SimpleNamespace(nodes=[_pt(52.600, -0.980, 3), _pt(52.601, -0.979, 4)],
                             tags={"highway": "residential", "name": "Castle Street"}))
    ways.add(SimpleNamespace(nodes=[_pt(52.601, -0.979, 4), _pt(52.602, -0.978, 5)],
                             tags={"highway": "residential", "name": "Mill Lane"}))
    ways.add(SimpleNamespace(nodes=[_pt(52.601, -0.979, 4), _pt(52.603, -0.978, 6)],
                             tags={"highway": "residential", "name": "Mill Lane"}))     # same street, same village: once
    ways.add(SimpleNamespace(nodes=[_pt(52.700, -1.000, 7), _pt(52.701, -1.0, 8)], tags={"highway": "motorway", "ref": "M99"}))
    ways.add_venue_way(SimpleNamespace(nodes=[_pt(52.59, -1.12), _pt(52.59, -1.10), _pt(52.58, -1.11)],
                                       tags={"leisure": "stadium", "name": "St. Bigton's Park Stadium"}))
    out = tmp_path / "graph"
    meta = builder.build(ways, out)
    assert meta["places"] == 3 and set(meta["extras"]) >= {"streets.txt", "place_names.json"}
    assert OsmPlaces.present(out)
    return OsmPlaces(out)


def test_the_town_a_point_is_in(tmp_path):
    osm = _build(tmp_path)
    assert osm.town_at(52.60, -1.10) == "Bigton"
    assert osm.town_at(52.63, -1.15) == "Bigton"           # 6 km out: still the city, no village nearer
    assert osm.town_at(52.601, -0.981) == "Smallby"          # the village it is in, not the big city 8 km away
    assert osm.town_at(52.62, -0.98) != "Tinyhurst"          # hamlets are not towns
    assert osm.town_at(55.0, -4.0) is None                   # nowhere near anywhere
    assert osm.town_at("x", None) is None


def test_streets_are_found_by_what_has_been_typed(tmp_path):
    osm = _build(tmp_path)
    found = osm.streets("castle st")
    # Both, the city's first: of many streets with one name, the bigger place's leads.
    assert [(r["name"], r["town"]) for r in found] == [("Castle Street", "Bigton"), ("Castle Street", "Smallby")]
    only = osm.streets("12 Castle Street, small")
    assert [(r["name"], r["town"]) for r in only] == [("Castle Street", "Smallby")]
    assert [r["name"] for r in osm.streets("mill lane")] == ["Mill Lane"]
    assert [(r["name"], r["town"]) for r in osm.streets("castle street smallby")] == [("Castle Street", "Smallby")]
    assert osm.streets("ca") == [] and osm.streets("nowhere road") == []
    assert osm.streets("M99") == []                           # a road number is not a street name


def test_venues_are_found_by_name_and_by_later_words(tmp_path):
    osm = _build(tmp_path)
    first = osm.streets("bigton royal")[0]
    assert (first["name"], first["kind"], first["town"]) == ("Bigton Royal Infirmary", "Hospital", "Bigton")
    assert osm.streets("royal infirmary")[0]["name"] == "Bigton Royal Infirmary"
    stadium = osm.streets("st bigtons park")[0]
    assert stadium["kind"] == "Stadium" and abs(stadium["lat"] - 52.5867) < 0.001
    assert osm.streets("buns") == []                          # bakeries are not on the list


def test_search_key_drops_punctuation():
    assert search_key("St. Mary's  Road") == "st marys road"
