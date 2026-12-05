from types import SimpleNamespace

from app.memory_census import census


def test_the_census_names_big_caches_by_where_they_live_and_counts_types():
    collector = SimpleNamespace(_trip_labels={i: {"route": "X6"} for i in range(5000)}, small={1: 2})
    result = census({"bods_collector": collector, "rows": list(range(3000)), "__name__": "app.main"})
    assert ["bods_collector._trip_labels", 5000] in result["containers"]
    assert ["rows", 3000] in result["containers"]
    assert not any(name.endswith(".small") for name, _ in result["containers"])
    assert result["objects"] > 0 and result["by_type"][0][1] > 0
