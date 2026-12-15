import json
from datetime import datetime, timedelta
from types import SimpleNamespace

from app.collectors.td import TDCollector
import app.collectors.td as td_module
import app.schedule_store as schedule_store_module
import app.state as state_module
from app.models import Vehicle
from app.schedule_store import ScheduleStore
from app.state import LiveState
from app.timeutils import london_tz
from tests.noon import pin_noon


def test_td_movement_is_enriched_with_matching_schedule(tmp_path, monkeypatch):
    now = pin_noon(monkeypatch, td_module, schedule_store_module, state_module)
    station_file = tmp_path / "stations.json"
    station_file.write_text(json.dumps({
        "12345": {"name": "Chesterfield", "lat": 53.235, "lon": -1.421, "tiploc": "CHFD"},
    }), encoding="utf-8")
    smart_file = tmp_path / "smart.json"
    smart_file.write_text(json.dumps([{
        "TD": "DY", "FROMBERTH": "A001", "TOBERTH": "A002", "STANOX": "12345",
    }]), encoding="utf-8")
    store = ScheduleStore(tmp_path / "schedule.sqlite")
    locations = [
        {"tiploc_code": "CHFD", "scheduled_departure": (now + timedelta(minutes=2)).strftime("%H%M")},
        {"tiploc_code": "LESTER", "scheduled_arrival": (now + timedelta(minutes=45)).strftime("%H%M")},
    ]
    with store._connect() as conn:
        conn.execute("INSERT INTO tiplocs(tiploc,stanox,description,lat,lon) VALUES('CHFD','12345','Chesterfield',53.235,-1.421)")
        conn.execute("INSERT INTO tiplocs(tiploc,stanox,description,lat,lon) VALUES('LESTER','12346','Leicester',52.631,-1.125)")
        conn.execute(
            """INSERT INTO schedules(train_uid,start_date,end_date,days_runs,stp_indicator,atoc_code,
                   signalling_id,origin_name,destination_name,locations_json)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            ("C2S53", (now-timedelta(days=1)).date().isoformat(),
             (now+timedelta(days=1)).date().isoformat(), "1111111", "P", "EM",
             "2S53", "Sheffield", "Leicester", json.dumps(locations)),
        )
    state = LiveState()
    collector = TDCollector(
        SimpleNamespace(td_topic="/topic/TD"), state, station_file, smart_file, store,
    )

    collector.handle_message(json.dumps({"CA_MSG": {
        "area_id": "DY", "from": "A001", "to": "A002", "descr": "2S53",
        "time": int(now.timestamp() * 1000),
    }}))

    train = state.get("td:DY:2S53")
    assert train is not None
    assert train.train_uid == "C2S53"
    assert train.operator == "East Midlands Railway"
    assert train.origin == "Sheffield"
    assert train.destination == "Leicester"
    assert train.next_location == "Leicester"
    assert train.estimate_path == []
    assert train.estimate_due_at > train.estimate_started_at
    first_started_at = train.estimate_started_at
    collector.handle_message(json.dumps({"CA_MSG": {
        "area_id": "DY", "from": "A001", "to": "A002", "descr": "2S53",
        "time": int((now + timedelta(seconds=10)).timestamp() * 1000),
    }}))
    assert state.get("td:DY:2S53").estimate_started_at == first_started_at


def bare_collector(tmp_path):
    station_file = tmp_path / "stations.json"
    station_file.write_text(json.dumps({
        "12345": {"name": "Leicester", "lat": 52.631, "lon": -1.125, "tiploc": "LESTER"},
        "12346": {"name": "Harborough", "lat": 52.478, "lon": -0.908, "tiploc": "MARKTH"},
    }), encoding="utf-8")
    smart_file = tmp_path / "smart.json"
    smart_file.write_text(json.dumps([
        {"TD": "DY", "FROMBERTH": "A001", "TOBERTH": "A002", "STANOX": "12345"},
        {"TD": "DY", "FROMBERTH": "A002", "TOBERTH": "A003", "STANOX": "12346"},
    ]), encoding="utf-8")
    state = LiveState()
    return TDCollector(SimpleNamespace(td_topic="/topic/TD"), state, station_file, smart_file), state


def td_message(collector, now, typ="CA", **fields):
    body = {"area_id": "DY", "from": "A001", "to": "A002", "descr": "1F10", "time": int(now.timestamp()*1000)}
    body.update(fields)
    collector.handle_message(json.dumps({f"{typ}_MSG": body}))


def test_td_does_not_move_unrelated_same_headcode_across_the_country(tmp_path):
    collector, state = bare_collector(tmp_path)
    now = datetime.now(london_tz())
    state.upsert(Vehicle(
        id="nr:unrelated", type="train", name="1F10", headcode="1F10", train_uid="FARAWAY",
        lat=55.9, lon=-3.1, last_updated=now-timedelta(seconds=30),
    ))
    td_message(collector, now)
    assert state.get("nr:unrelated").lat == 55.9
    assert state.get("nr:unrelated").train_uid == "FARAWAY"
    assert state.get("td:DY:1F10").lat == 52.631


def test_td_keeps_exact_uid_when_enriching_nearby_trust_train(tmp_path):
    collector, state = bare_collector(tmp_path)
    now = datetime.now(london_tz())
    state.upsert(Vehicle(
        id="nr:known", type="train", name="1F10", headcode="1F10", train_uid="EXACT1",
        lat=52.631, lon=-1.125, last_updated=now-timedelta(seconds=10),
        rail_event_type="Arrival", destination="Sheffield", source="Network Rail TRUST",
        next_lat=53, next_lon=-1, next_location="Old next report",
    ))
    td_message(collector, now)
    train = state.get("nr:known")
    assert train.train_uid == "EXACT1"
    assert train.destination == "Sheffield"
    assert train.rail_event_type is None
    assert train.rail_stanox == "12345"
    assert train.next_location is None


def test_td_berth_cancellation_is_not_a_fresh_position(tmp_path):
    collector, state = bare_collector(tmp_path)
    now = datetime.now(london_tz())
    td_message(collector, now, **{"from": "A002", "to": "A003"})
    td_message(collector, now+timedelta(seconds=10), "CB", **{"from": "A001", "to": ""})
    train = state.get("td:DY:1F10")
    assert train.lat == 52.478
    assert train.last_updated == now.replace(microsecond=(now.microsecond//1000)*1000)


def test_td_older_report_does_not_restore_obsolete_berth(tmp_path):
    collector, state = bare_collector(tmp_path)
    now = datetime.now(london_tz()).replace(microsecond=0)
    td_message(collector, now)
    td_message(collector, now-timedelta(seconds=15))
    assert state.get("td:DY:1F10").last_updated == now


def test_td_step_with_only_origin_mapping_keeps_an_explicit_estimated_position(tmp_path):
    collector, state = bare_collector(tmp_path)
    td_message(collector, datetime.now(london_tz()), to="UNKNOWN")
    train = state.get("td:DY:1F10")
    assert train is not None
    assert train.lat == 52.631
    assert train.position_method == "estimated"
    assert "unresolved step" in train.position_label


def test_unmapped_td_step_holds_the_same_marker_until_next_mapped_berth(tmp_path):
    collector, state = bare_collector(tmp_path)
    now = datetime.now(london_tz()).replace(microsecond=0)
    td_message(collector, now)
    td_message(collector, now + timedelta(seconds=12), **{"from": "UNKNOWN", "to": "UNKNOWN"})
    train = state.get("td:DY:1F10")
    assert train.lat == 52.631
    assert train.last_updated == now + timedelta(seconds=12)
    assert train.status == "TD live • next berth unresolved"


def test_td_uses_smart_departure_offset_instead_of_restarting_at_station(tmp_path, monkeypatch):
    now = pin_noon(monkeypatch, td_module, schedule_store_module, state_module)
    station_file = tmp_path / "stations.json"
    station_file.write_text(json.dumps({
        "59318": {"name": "Hinckley", "lat": 52.535, "lon": -1.371, "tiploc": "HINCKLY"},
    }), encoding="utf-8")
    smart_file = tmp_path / "smart.json"
    smart_file.write_text(json.dumps([{
        "TD": "WG", "FROMBERTH": "2976", "TOBERTH": "2970", "STANOX": "59318",
        "EVENT": "B", "BERTHOFFSET": "-82",
    }]), encoding="utf-8")
    store = ScheduleStore(tmp_path / "schedule.sqlite")
    with store._connect() as conn:
        conn.executemany(
            "INSERT INTO tiplocs(tiploc,stanox,description,lat,lon) VALUES(?,?,?,?,?)",
            [
                ("HINCKLY", "59318", "Hinckley", 52.535, -1.371),
                ("NARBORO", "59301", "Narborough", 52.571, -1.203),
                ("LESTER", "59300", "Leicester", 52.631, -1.125),
            ],
        )
        conn.execute(
            """INSERT INTO schedules(train_uid,start_date,end_date,days_runs,stp_indicator,atoc_code,
                   signalling_id,origin_name,destination_name,locations_json)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (
                "C1P04", (now-timedelta(days=1)).date().isoformat(),
                (now+timedelta(days=1)).date().isoformat(), "1111111", "P", "XC",
                "1P04", "Birmingham", "Leicester", json.dumps([
                    {"tiploc_code": "HINCKLY", "scheduled_departure": now.strftime("%H%M")},
                    {"tiploc_code": "NARBORO", "scheduled_arrival": (now+timedelta(minutes=10)).strftime("%H%M")},
                    {"tiploc_code": "LESTER", "scheduled_arrival": (now+timedelta(minutes=20)).strftime("%H%M")},
                ]),
            ),
        )
    state = LiveState()
    collector = TDCollector(SimpleNamespace(td_topic="/topic/TD"), state, station_file, smart_file, store)

    collector.handle_message(json.dumps({"CA_MSG": {
        "area_id": "WG", "from": "2976", "to": "2970", "descr": "1P04",
        "time": int(now.timestamp() * 1000),
    }}))

    train = state.get("td:WG:1P04")
    assert train is not None
    assert train.rail_event_type == "Departure"
    assert train.estimate_started_at == now - timedelta(seconds=82)
    assert train.estimate_due_at == now + timedelta(minutes=10, seconds=-82)
    assert train.next_tiploc == "NARBORO"
    assert "corrected -82s" in train.position_label

    collector.handle_message(json.dumps({"CA_MSG": {
        "area_id": "WG", "from": "UNKNOWN", "to": "UNKNOWN", "descr": "1P04",
        "time": int((now + timedelta(minutes=11)).timestamp() * 1000),   # past the 90 s arrival grace
    }}))

    advanced = state.get("td:WG:1P04")
    assert advanced.reported_lat == 52.571
    assert advanced.reported_lon == -1.203
    assert advanced.next_location == "Leicester"
    assert advanced.next_tiploc == "LESTER"
    assert advanced.estimate_started_at == now + timedelta(minutes=10, seconds=-82)
    assert advanced.position_method == "estimated"
    assert "matched published railway schedule" in advanced.position_label


def test_elapsed_train_leg_advances_without_another_td_message_or_click(tmp_path, monkeypatch):
    now = pin_noon(monkeypatch, td_module, schedule_store_module, state_module)
    station_file = tmp_path / "stations.json"
    station_file.write_text(json.dumps({
        "59318": {"name": "Hinckley", "lat": 52.535, "lon": -1.371, "tiploc": "HINCKLY"},
    }), encoding="utf-8")
    smart_file = tmp_path / "smart.json"
    smart_file.write_text(json.dumps([{
        "TD": "WG", "FROMBERTH": "2976", "TOBERTH": "2970", "STANOX": "59318",
        "EVENT": "B",
    }]), encoding="utf-8")
    store = ScheduleStore(tmp_path / "schedule.sqlite")
    with store._connect() as conn:
        conn.executemany(
            "INSERT INTO tiplocs(tiploc,stanox,description,lat,lon) VALUES(?,?,?,?,?)",
            [
                ("HINCKLY", "59318", "Hinckley", 52.535, -1.371),
                ("NARBORO", "59301", "Narborough", 52.571, -1.203),
                ("LESTER", "59300", "Leicester", 52.631, -1.125),
            ],
        )
        conn.execute(
            """INSERT INTO schedules(train_uid,start_date,end_date,days_runs,stp_indicator,atoc_code,
                   signalling_id,origin_name,destination_name,locations_json)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (
                "C1P04", (now-timedelta(days=1)).date().isoformat(),
                (now+timedelta(days=1)).date().isoformat(), "1111111", "P", "XC",
                "1P04", "Birmingham", "Leicester", json.dumps([
                    {"tiploc_code": "HINCKLY", "scheduled_departure": now.strftime("%H%M")},
                    {"tiploc_code": "NARBORO", "scheduled_arrival": (now+timedelta(minutes=5)).strftime("%H%M"),
                     "scheduled_departure": (now+timedelta(minutes=6)).strftime("%H%M")},
                    {"tiploc_code": "LESTER", "scheduled_arrival": (now+timedelta(minutes=12)).strftime("%H%M")},
                ]),
            ),
        )
    state = LiveState()
    collector = TDCollector(SimpleNamespace(td_topic="/topic/TD"), state, station_file, smart_file, store)
    td_message(collector, now, area_id="WG", **{"from": "2976", "to": "2970", "descr": "1P04"})

    first = state.get("td:WG:1P04")
    assert first.next_tiploc == "NARBORO"
    # After the 90 s grace an unconfirmed stop is given (see test_running_profile).
    assert collector.advance_live_estimates(now + timedelta(minutes=8)) == 1

    moved = state.get("td:WG:1P04")
    assert moved.reported_lat == 52.571
    assert moved.next_tiploc == "LESTER"
    assert moved.estimate_started_at == now + timedelta(minutes=6)
    assert moved.last_updated == first.last_updated
    assert "after the last confirmed" in moved.position_label


def test_an_early_arrival_step_keeps_the_train_approaching_until_it_really_arrives(tmp_path, monkeypatch):
    # Hinckley, 07:35: the map had 1K03 standing at platform 1 while it was
    # still coming in; it arrived about 90 s later. The arrival step fires as
    # the train passes the signal before the platform (84 s early, per SMART).
    now = pin_noon(monkeypatch, td_module, schedule_store_module, state_module)
    station_file = tmp_path / "stations.json"
    station_file.write_text(json.dumps({
        "59318": {"name": "Hinckley", "lat": 52.535, "lon": -1.371, "tiploc": "HINCKLY"},
    }), encoding="utf-8")
    smart_file = tmp_path / "smart.json"
    smart_file.write_text(json.dumps([{
        "TD": "WG", "FROMBERTH": "2982", "TOBERTH": "2976", "STANOX": "59318",
        "EVENT": "A", "BERTHOFFSET": "84",
    }]), encoding="utf-8")
    store = ScheduleStore(tmp_path / "schedule.sqlite")
    with store._connect() as conn:
        conn.executemany(
            "INSERT INTO tiplocs(tiploc,stanox,description,lat,lon) VALUES(?,?,?,?,?)",
            [("NUNEATN", "59400", "Nuneaton", 52.526, -1.464), ("HINCKLY", "59318", "Hinckley", 52.535, -1.371),
             ("NARBORO", "59301", "Narborough", 52.571, -1.203)],
        )
        conn.execute(
            """INSERT INTO schedules(train_uid,start_date,end_date,days_runs,stp_indicator,atoc_code,
                   signalling_id,origin_name,destination_name,locations_json)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            ("G66618", (now - timedelta(days=1)).date().isoformat(), (now + timedelta(days=1)).date().isoformat(),
             "1111111", "P", "XC", "1K03", "Birmingham", "Leicester", json.dumps([
                 {"tiploc_code": "NUNEATN", "scheduled_departure": (now - timedelta(minutes=7)).strftime("%H%M")},
                 {"tiploc_code": "HINCKLY", "scheduled_arrival": now.strftime("%H%M"),
                  "scheduled_departure": (now + timedelta(minutes=1)).strftime("%H%M")},
                 {"tiploc_code": "NARBORO", "scheduled_arrival": (now + timedelta(minutes=10)).strftime("%H%M")},
             ])),
        )
    state = LiveState()
    collector = TDCollector(SimpleNamespace(td_topic="/topic/TD"), state, station_file, smart_file, store)
    # On its way in from Nuneaton, on a leg that ends at Hinckley.
    approach = [[52.526, -1.464], [52.530, -1.420], [52.535, -1.371]]
    from app.models import Vehicle
    state.upsert(Vehicle(id="td:WG:1K03", type="train", name="1K03", headcode="1K03", lat=52.530, lon=-1.420,
                         train_uid="G66618", source="Network Rail TD", last_updated=now - timedelta(minutes=2),
                         position_method="estimated", estimate_path=approach, next_tiploc="HINCKLY", next_location="Hinckley",
                         estimate_started_at=now - timedelta(minutes=6), estimate_due_at=now + timedelta(seconds=30)))
    collector.handle_message(json.dumps({"CA_MSG": {
        "area_id": "WG", "from": "2982", "to": "2976", "descr": "1K03", "time": int(now.timestamp() * 1000)}}))
    train = state.get("td:WG:1K03")
    arrives = now + timedelta(seconds=84)
    assert train.rail_event_type == "Arrival"
    assert train.next_tiploc == "HINCKLY" and train.estimate_due_at == arrives      # still coming in
    assert train.estimate_path == approach and "Approaching Hinckley" in train.position_label
    collector.advance_live_estimates(now + timedelta(seconds=60))
    assert state.get("td:WG:1K03").next_tiploc == "HINCKLY"                         # not yet
    collector.advance_live_estimates(arrives + timedelta(seconds=1))
    train = state.get("td:WG:1K03")
    assert train.next_tiploc == "NARBORO"                                           # arrived: stop, then onward
    assert (train.lat, train.lon) == (52.535, -1.371)


def test_crosscountry_timing_load_names_the_170_rather_than_guessing_voyager_from_the_route():
    from app.train_identity import infer_train_family
    turbostar = infer_train_family(operator_code="XC", power_type="DMU", origin="Birmingham New Street",
                                   destination="Leicester", timing_load="E")
    assert turbostar["label"] == "Class 170 Turbostar"
    voyager = infer_train_family(operator_code="XC", power_type="DMU", origin="Birmingham New Street",
                                 destination="Edinburgh", timing_load="V")
    assert voyager["label"] == "Class 220/221 Voyager family"
