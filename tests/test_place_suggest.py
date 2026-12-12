from app.place_suggest import PlaceSuggest


class FakeResponse:
    def __init__(self, payload, status=200):
        self._payload, self.status_code = payload, status

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class FakeSession:
    def __init__(self, routes):
        self.routes, self.calls, self.headers = routes, [], {}

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, dict(params or {})))
        for start, payload in self.routes.items():
            if url.startswith(start):
                return FakeResponse(payload(url, params or {}) if callable(payload) else payload)
        return FakeResponse({}, 404)


STATIONS = [
    {"name": "Hinckley", "crs": "HNK", "lat": 52.538, "lon": -1.372},
    {"name": "Coleshill Parkway", "crs": "CEH", "lat": 52.516, "lon": -1.708},
    {"name": "Leicester", "crs": "LEI", "lat": 52.631, "lon": -1.125},
]

PLACES = {"result": [
    {"name_1": "Hinckley", "local_type": "Town", "county_unitary": "Leicestershire", "latitude": 52.54, "longitude": -1.37},
    {"name_1": "Hinckley Wood", "local_type": "Hamlet", "county_unitary": "Somewhere", "latitude": 51.1, "longitude": -0.5},
    {"name_1": "Hinckley Road", "local_type": "Named Road", "latitude": 52.6, "longitude": -1.2},
]}


def suggester(routes=None, osm=None):
    session = FakeSession(routes or {"https://api.postcodes.io/places": PLACES})
    return PlaceSuggest(lambda: STATIONS, lambda: osm, session=session), session


class FakeOsm:
    """The OpenStreetMap streets index (app/osm_places.py), as far as suggestions use it."""

    def __init__(self, rows):
        self.rows, self.asked = rows, []

    def streets(self, query, limit=5):
        self.asked.append(query)
        return [r for r in self.rows if query.casefold().startswith(r["name"].casefold()[:6])][:limit]


def test_a_town_and_its_station_are_suggested_from_the_first_letters():
    places, _ = suggester()
    rows = places.suggest("hinck")
    names = [(row["name"], row["kind"]) for row in rows]
    # Town and station in the same spot read once: the planner finds the station by name either way.
    assert [name for name, _ in names].count("Hinckley") == 1
    assert names[0][0] == "Hinckley"
    assert all(row["kind"] != "town" or row["name"] != "Hinckley Road" for row in rows)   # roads are not settlements
    town = next(row for row in rows if row["kind"] == "town" and row["name"] == "Hinckley")
    assert town["detail"] == "Town · Leicestershire"
    assert "_score" not in town


def test_a_station_is_found_by_its_code_and_by_a_later_word():
    places, _ = suggester({"https://api.postcodes.io/places": {"result": []}})
    assert places.suggest("CEH")[0]["name"] == "Coleshill Parkway"
    assert places.suggest("parkway")[0]["crs"] == "CEH"


def test_the_same_letters_typed_again_cost_nothing():
    places, session = suggester()
    places.suggest("hinck")
    places.suggest("Hinck ")
    assert len(session.calls) == 1
    assert places.stats["cached"] == 1


def test_a_full_postcode_is_looked_up_and_a_partial_one_lists_postcodes():
    routes = {
        "https://api.postcodes.io/postcodes/LE10%201AA": {"result": {"postcode": "LE10 1AA", "latitude": 52.5, "longitude": -1.4, "admin_district": "Hinckley and Bosworth"}},
        "https://api.postcodes.io/outcodes/LE10": {"result": {"latitude": 52.53, "longitude": -1.38, "admin_district": ["Blaby", "Hinckley and Bosworth"]}},
        "https://api.postcodes.io/postcodes": {"result": [{"postcode": "LE10 0AA", "latitude": 52.52, "longitude": -1.37, "admin_district": "Hinckley and Bosworth"}]},
    }
    places, session = suggester(routes)
    full = places.suggest("le101aa")
    assert [row["name"] for row in full] == ["LE10 1AA"]
    assert full[0]["kind"] == "postcode" and "Hinckley and Bosworth" in full[0]["detail"]
    district = places.suggest("LE10")
    assert district[0]["name"] == "LE10" and district[0]["detail"] == "Postcode area · Blaby / Hinckley and Bosworth"
    assert "LE10 0AA" in [row["name"] for row in district]
    assert not any(row["kind"] == "station" for row in district)


def test_streets_and_venues_come_from_our_own_index_with_no_request():
    osm = FakeOsm([{"name": "Castle Street", "town": "Hinckley", "kind": "", "lat": 52.54, "lon": -1.37},
                   {"name": "Leicester Royal Infirmary", "town": "Leicester", "kind": "Hospital", "lat": 52.63, "lon": -1.13}])
    places, session = suggester({"https://api.postcodes.io/places": {"result": []}}, osm=osm)
    rows = places.suggest("castle street hinckley")
    assert (rows[0]["name"], rows[0]["kind"], rows[0]["detail"]) == ("Castle Street, Hinckley", "street", "Street")
    hospital = places.suggest("leicester royal")
    assert ("Leicester Royal Infirmary", "Hospital") in [(r["name"], r["detail"]) for r in hospital]
    assert all("postcodes.io" in url for url, _ in session.calls)       # nothing else leaves the server
    assert PlaceSuggest(lambda: STATIONS, session=FakeSession({}))._streets("castle street") == []   # index still loading


def test_a_failing_source_leaves_the_others():
    class Broken(FakeSession):
        def get(self, url, params=None, timeout=None):
            raise RuntimeError("down")
    places = PlaceSuggest(lambda: STATIONS, session=Broken({}))
    rows = places.suggest("leicester")
    assert [row["name"] for row in rows] == ["Leicester"]
    assert places.stats["errors"] == 1


def test_the_endpoint_answers_with_places(monkeypatch):
    from fastapi.testclient import TestClient
    import app.main as main
    places, _ = suggester()
    monkeypatch.setattr(main, "_place_suggest", places)
    with TestClient(main.app) as client:
        response = client.get("/api/journeys/places", params={"q": "hinck"})
    assert response.status_code == 200
    assert response.json()["places"][0]["name"] == "Hinckley"
    assert "max-age" in response.headers["cache-control"]
