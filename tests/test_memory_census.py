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


def test_vehicles_share_one_empty_fields_set_instead_of_one_each():
    import copy
    from app.models import FIELDS_NOT_TRACKED, Vehicle
    a = Vehicle(id="1", type="bus", name="X6", lat=52.5, lon=-1.3, route="X6")
    b = copy.deepcopy(a)
    b.delay_minutes = 4
    c = a.model_copy(update={"name": "X7"})
    assert a.__pydantic_fields_set__ is b.__pydantic_fields_set__ is c.__pydantic_fields_set__ is FIELDS_NOT_TRACKED
    assert len(FIELDS_NOT_TRACKED) == 0 and b.delay_minutes == 4 and c.name == "X7"
    assert a.model_dump(exclude_none=True)["route"] == "X6"


def test_a_big_single_object_is_broken_down_by_attribute():
    from app.memory_census import deep_sizes
    timetables = SimpleNamespace(_labels={i: [i, i + 1] for i in range(30000)}, _small=[1])
    result = deep_sizes({"smart_places": SimpleNamespace(bus_timetables=timetables)})
    assert result["inside"]["smart_places.bus_timetables"][0][0] == "_labels"


def test_the_census_says_where_resident_memory_sits():
    """Python data was 700 MB of a 1,650 MB process: the rest is named by kind."""
    from app.memory import process_breakdown
    out = process_breakdown()
    assert out["python_blocks"] > 0
    if "rss_mb" in out:                        # Linux
        assert out["rss_mb"] >= out["anonymous_mb"] >= 0
        assert out["biggest_mappings"] and all(len(item) == 2 for item in out["biggest_mappings"])
    if "malloc" in out:                        # glibc
        assert set(out["malloc"]) == {"in_use_mb", "free_kept_mb", "large_mmap_mb", "heap_mb"}
