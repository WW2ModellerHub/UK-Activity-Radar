from app.search import ActivitySearch


class EmptyState:
    def all_activities(self, **kwargs):
        return []


class Osm:
    def streets(self, query, limit=5):
        if query.casefold().startswith("castle street"):
            return [{"name": "Castle Street", "town": "Hinckley", "kind": "", "lat": 52.54, "lon": -1.37}]
        return []


def test_streets_are_found_in_our_own_index_before_asking_nominatim():
    search = ActivitySearch(EmptyState(), "https://nominatim.test/search", places=lambda: Osm())

    def no_requests(*args, **kwargs):
        raise AssertionError("no request should leave the server")
    search._session.get = no_requests
    result = search._street_geocode("Castle Street, Hinckley")
    assert (result["name"], result["source"], result["lat"]) == ("Castle Street, Hinckley", "OpenStreetMap", 52.54)
    assert ActivitySearch(EmptyState(), "x")._street_geocode("Castle Street") is None    # index still loading
