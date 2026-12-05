from types import SimpleNamespace

from app.memory_census import census


def test_the_census_names_big_caches_by_where_they_live_and_counts_types():
    collector = SimpleNamespace(_trip_labels={i: {"route": "X6"} for i in range(5000)}, small={1: 2})
    result = census({"bods_collector": collector, "rows": list(range(3000)), "__name__": "app.main"})
    assert ["bods_collector._trip_labels", 5000] in result["containers"]
    assert ["rows", 3000] in result["containers"]
    assert not any(name.endswith(".small") for name, _ in result["containers"])
    assert result["objects"] > 0 and result["by_type"][0][1] > 0


def test_memory_is_measured_by_part_so_the_biggest_holder_is_named():
    from app.memory_census import deep_sizes
    big = SimpleNamespace(_labels={i: "label-%d" % i * 20 for i in range(20000)}, tiny=[1])
    shared = list(range(50000))
    result = deep_sizes({"bus_timetables": big, "a": shared, "b": shared, "__name__": "x", "helper": len})
    names = [where for where, _ in result["parts"]]
    assert names[0] == "bus_timetables._labels" and result["parts"][0][1] > 5
    assert names.count("a") + names.count("b") == 1          # shared data counted once
    assert result["complete"] and "helper" not in names


def test_the_deep_measure_stops_at_its_limit_instead_of_growing():
    from app.memory_census import deep_sizes
    result = deep_sizes({"rows": [[i] for i in range(50000)]}, max_objects=1000)
    assert result["complete"] is False and result["objects_walked"] <= 1100


def test_the_deep_measure_is_skipped_without_headroom(monkeypatch):
    from app import main
    main._take_deep_census(main.DEEP_CENSUS_BELOW_MB + 10)
    assert "skipped" in main._runtime["memory_by_part"]


def test_the_biggest_collections_are_broken_down_by_field():
    from app.memory_census import deep_sizes
    rows = {i: SimpleNamespace(path=[[52.0 + i, -1.0 + j] for j in range(40)], name="x") for i in range(3000)}
    result = deep_sizes({"state": SimpleNamespace(_vehicles=rows)})
    fields = dict(result["inside"]["state._vehicles"])
    assert max(fields, key=fields.get) == "path"
