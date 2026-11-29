"""Place search results a person can read."""
from app.search_places_tidy import indicator_words, tidy_places


def test_stop_shorthand_in_words():
    assert indicator_words("opp") == "opposite" and indicator_words("adj") == "next to"
    assert indicator_words("o/s") == "outside" and indicator_words("E-bound") == "eastbound"
    assert indicator_words("SW-bound") == "south-westbound" and indicator_words("Stop A") == "Stop A"
    assert indicator_words("1800EH43641") is None and indicator_words("") is None


def test_one_row_per_place_tidy_names_and_nearby_stops_first():
    rows = [
        {"id": "rail-station:LEI", "place_type": "rail_station", "name": "LEICESTER", "subtitle": "Rail station • LEI"},
        {"id": "rail-station:LEI", "place_type": "rail_station", "name": "Leicester Rail Station", "subtitle": "Rail station • LEI"},
        {"id": "bus-stop:far", "place_type": "bus_stop", "name": "Leicester Avenue", "subtitle": "Bus stop • opp", "lat": 51.5, "lon": 0.6},
        {"id": "bus-stop:near", "place_type": "bus_stop", "name": "Leicester Road", "subtitle": "Bus stop • adj", "lat": 52.54, "lon": -1.37},
        {"id": "bus-stop:code", "place_type": "bus_stop", "name": "Leicester Walk", "subtitle": "Bus stop • 13003212C", "lat": 52.0, "lon": -1.0},
    ]
    towns = {(52.54, -1.37): "Hinckley", (51.5, 0.6): "Southend-on-Sea"}
    out = tidy_places(rows, near=(52.54, -1.37), town=lambda lat, lon: towns.get((lat, lon)))
    assert [r["id"] for r in out] == ["rail-station:LEI", "bus-stop:near", "bus-stop:code", "bus-stop:far"]
    assert out[0]["name"] == "Leicester"
    assert out[1]["subtitle"] == "Bus stop · Hinckley · next to" and out[1]["town"] == "Hinckley"
    assert out[2]["subtitle"] == "Bus stop"                                   # a code, not words: left out
    assert out[3]["subtitle"] == "Bus stop · Southend-on-Sea · opposite"
