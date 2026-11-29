"""Walk-up train fares from the official fares data."""
import zipfile
from datetime import date

from app.rail_fares import RailFares, build
from app.route_pages import route_page


def _distribution(tmp_path):
    # Fixed-width records as in the RJFAF distribution (RSPS5045).
    loc = [
        "RL" + "7018700" + "31122999" + "03092026" + "25092017" + "70 " + "1870" + "HINCKLEY (LEICS)" + "HNK" + "00272" + "  " + "   " + "1870  ",
        "RL" + "7019470" + "31122999" + "03092026" + "07042017" + "70 " + "1947" + "LEICESTER       " + "LEI" + "00097" + "  " + "   " + "1947  ",
        "RL" + "7010770" + "31122999" + "03092026" + "07042017" + "70 " + "1077" + "NUNEATON        " + "NUN" + "00284" + "  " + "   " + "1077  ",
        "RL" + "7014440" + "31122999" + "03092026" + "07042017" + "70 " + "1444" + "LONDON EUSTON   " + "EUS" + "00001" + "  " + "   " + "1072  ",
    ]
    ffl = [
        "/!! Start of file",
        # Hinckley-Leicester, any permitted, reversible.
        "RF" + "1870" + "1947" + "01000" + "000" + "A" + "R" + "31122999" + "02032025" + "IXC" + "00Y" + "0047739",
        # Expired flow: ignored.
        "RF" + "1870" + "1947" + "00024" + "000" + "A" + "R" + "01012020" + "02032019" + "IXC" + "00N" + "0000002",
        # Child fares (status 001): ignored.
        "RF" + "1870" + "1947" + "01000" + "001" + "A" + "R" + "31122999" + "02032025" + "IXC" + "00Y" + "0000003",
        # Nuneaton to London Terminals (fare group 1072), one way only.
        "RF" + "1077" + "1072" + "00024" + "000" + "A" + "S" + "31122999" + "02032025" + "ILN" + "00Y" + "0000004",
        "RT" + "0047739" + "SDS" + "00001520" + "  ",
        "RT" + "0047739" + "SDR" + "00001580" + "  ",
        "RT" + "0047739" + "CDS" + "00001200" + "BX",
        "RT" + "0047739" + "7DS" + "00006130" + "  ",          # a season ticket: not shown
        "RT" + "0000002" + "SDS" + "00000100" + "  ",
        "RT" + "0000003" + "SDS" + "00000760" + "  ",
        "RT" + "0000004" + "SVR" + "00004390" + "  ",
        "RF" + "1870" + "1947" + "00024" + "000" + "A" + "R" + "31122999" + "02032025" + "IXC" + "00N" + "0683952",
        "RT" + "0683952" + "ADV" + "00000650" + "XV",
        "RT" + "0683952" + "ADX" + "00000500" + "XV",          # a dearer-sounding Advance with no railcard discount, cheaper
    ]
    def tty(code, description, kind, category):
        return "R" + code + "31122999" + "17072019" + "16072019" + description.ljust(15) + "2" + kind + "S" + "x" * 64 + category
    types = [tty("SDS", "ANYTIME DAY S", "S", "01"), tty("SDR", "ANYTIME DAY R", "R", "01"), tty("CDS", "OFF-PEAK DAY S", "S", "04"),
             tty("SVR", "OFF-PEAK R", "R", "03"), tty("7DS", "7 DAY SEASON", "N", "05"),
             tty("ADV", "ADVANCE", "S", "17"), tty("ADX", "ADVANCE", "S", "19")]
    # 16-25 Railcard: adult status 003 (at the end of the record).
    rlc = ["YNG" + "31122999" + "02032025" + "02032025" + "A" + "16-25 RAILCARD".ljust(20) + "YNYN" + "YNG" + "Y" + "0" * 50 + " " * 8 + "Y" + "ZMA" + "003" + "XXX" + "XXX"]
    dis = ["D003" + "31122999" + "01" + "0334", "D003" + "31122999" + "04" + "0334", "D003" + "31122999" + "03" + "0334",
           "D003" + "31122999" + "17" + "0334", "D003" + "31122999" + "19" + "X000",
           "D001" + "31122999" + "01" + "0500", "D001" + "31122999" + "04" + "0500", "D001" + "31122999" + "17" + "0500"]
    rcm = ["YNG" + "CDS" + "31122999" + "02032025" + "00001200"]
    rte = ["RR" + "01000" + "31122999" + "22062020" + "23062020" + ".               ",
           "RR" + "00024" + "31122999" + "22092026" + "10102022" + "LNR & WMR ONLY  " + "LNR & WMR ONLY"]
    path = tmp_path / "RJFAF952.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("RJFAF952LOC.txt", "\r\n".join(loc) + "\r\n")
        archive.writestr("RJFAF952FFL.txt", "\r\n".join(ffl) + "\r\n")
        archive.writestr("RJFAF952RTE.txt", "\r\n".join(rte) + "\r\n")
        archive.writestr("RJFAF952FSC.txt", "")
        archive.writestr("RJFAF952TTY.txt", "\r\n".join(types) + "\r\n")
        archive.writestr("RJFAF952RLC.txt", "\r\n".join(rlc) + "\r\n")
        archive.writestr("RJFAF952DIS.txt", "\r\n".join(dis) + "\r\n")
        archive.writestr("RJFAF952RCM.txt", "\r\n".join(rcm) + "\r\n")
    return path


def test_walk_up_and_advance_fares_between_two_stations(tmp_path):
    zip_path = _distribution(tmp_path)
    assert build(zip_path, tmp_path / "fares.sqlite") == 7          # adult walk-up and Advance (an expired one is kept, skipped by date)
    fares = RailFares(zip_path, tmp_path / "fares.sqlite")
    assert fares.ready()
    on = date(2026, 11, 29)
    assert fares.between("HNK", "LEI", on) == [
        {"name": "Anytime Day Single", "pence": 1520, "route": None},
        {"name": "Anytime Day Return", "pence": 1580, "route": None},
        {"name": "Off-Peak Day Single", "pence": 1200, "route": None},
        {"name": "Advance Single", "pence": 500, "route": "LNR & WMR Only", "advance": True}]
    assert fares.between("LEI", "HNK", on)[0]["pence"] == 1520           # a reversible flow works both ways
    # A station prices as its fare group: Euston is in London Terminals.
    assert fares.between("NUN", "EUS", on) == [{"name": "Off-Peak Return", "pence": 4390, "route": "LNR & WMR Only"}]
    assert fares.between("EUS", "NUN", on) == []                          # that flow is one way only
    assert fares.between("HNK", "XXX", on) == [] and fares.between("HNK", "HNK", on) == []


def test_railcard_and_child_prices(tmp_path):
    zip_path = _distribution(tmp_path)
    build(zip_path, tmp_path / "fares.sqlite")
    fares = RailFares(zip_path, tmp_path / "fares.sqlite")
    on = date(2026, 11, 29)
    young = {row["name"]: row for row in fares.between("HNK", "LEI", on, "YNG")}
    assert young["Anytime Day Single"]["railcard_pence"] == 1010          # 1520 less 33.4%, rounded down to 5p
    assert young["Off-Peak Day Single"]["railcard_pence"] == 795
    assert young["Off-Peak Day Single"]["railcard_minimum"] == 1200       # the minimum, shown beside it (peak times only)
    assert "railcard_minimum" not in young["Anytime Day Single"]
    # The cheapest Advance (ADX, £5) has no railcard discount in its category.
    assert young["Advance Single"]["pence"] == 500 and "railcard_pence" not in young["Advance Single"]
    child = {row["name"]: row for row in fares.between("HNK", "LEI", on, "CHILD")}
    assert child["Anytime Day Single"]["railcard_pence"] == 760 and child["Off-Peak Day Single"]["railcard_pence"] == 600
    assert all("railcard_pence" not in row for row in fares.between("HNK", "LEI", on, "XXX"))     # unknown railcard


def test_not_ready_until_built_and_rebuilt_for_a_new_distribution(tmp_path):
    zip_path = _distribution(tmp_path)
    fares = RailFares(zip_path, tmp_path / "fares.sqlite")
    assert not fares.ready() and fares.between("HNK", "LEI") == []
    build(zip_path, tmp_path / "fares.sqlite")
    newer = tmp_path / "RJFAF953.zip"
    newer.write_bytes(zip_path.read_bytes())
    assert not RailFares(newer, tmp_path / "fares.sqlite").ready()      # built from another distribution


def test_route_pages_show_fares_and_answer_how_much():
    frm = {"name": "Hinckley", "crs": "HNK", "lat": 52.535, "lon": -1.372, "path": "/station/hinckley-hnk"}
    to = {"name": "Leicester", "crs": "LEI", "lat": 52.631, "lon": -1.125, "path": "/station/leicester-lei"}
    fares = [{"name": "Anytime Day Single", "pence": 1520, "route": None, "railcard_pence": 1010},
             {"name": "Off-Peak Day Single", "pence": 1200, "route": None, "railcard_pence": 795},
             {"name": "Advance Single", "pence": 500, "route": "XC Only", "advance": True}]
    page = route_page("https://x.test", frm, to, {"trains": []}, fares=fares)
    assert "<h2>Hinckley to Leicester train fares</h2>" in page
    assert "<th>Ticket</th><th>Adult</th><th>With a Railcard</th>" in page
    assert "<td>Off-Peak Day Single</td><td class=time>£12.00</td><td class=time>£7.95</td>" in page
    assert "<td>Advance Single<small>one booked train, from · XC Only</small></td><td class=time>£5.00</td><td class=time>—</td>" in page
    assert "fares from £5.00" in page and "times, fares and journey time" in page
    assert "How much is the train from Hinckley to Leicester?" in page
    assert "From £12.00 (Off-Peak Day Single, adult, standard class, bought on the day)." in page
    assert "Advance tickets for one booked train from £5.00." in page


def test_a_journey_gets_one_through_fare_for_its_trains(monkeypatch):
    import app.main as main
    asked = []

    class Fares:
        def between(self, a, b, on=None, railcard=None):
            asked.append((a, b, on, railcard))
            return [{"name": "Off-Peak Day Single", "pence": 1200, "route": None}]
    monkeypatch.setattr(main, "rail_fares", Fares())
    journeys = [{"legs": [
        {"mode": "bus", "route": "158", "from": "Barwell", "to": "Hinckley"},
        {"mode": "train", "from": "Hinckley", "to": "Nuneaton", "from_crs": "HNK", "to_crs": "NUN", "departs": "2026-12-01T10:38:00+00:00"},
        {"mode": "train", "from": "Nuneaton", "to": "Coventry", "from_crs": "NUN", "to_crs": "COV", "departs": "2026-12-01T10:57:00+00:00"}]},
        {"legs": [{"mode": "bus", "route": "48", "from": "Hinckley", "to": "Coventry"}]}]
    main._add_train_fares(journeys, "YNG")
    assert asked == [("HNK", "COV", date(2026, 12, 1), "YNG")]           # first station to last, one ticket
    assert journeys[0]["fares"] == {"from": "Hinckley", "to": "Coventry", "railcard": "16-25 Railcard",
                                    "tickets": [{"name": "Off-Peak Day Single", "pence": 1200, "route": None}]}
    asked.clear()
    main._add_train_fares([{"legs": journeys[0]["legs"]}], "NOT-A-CARD")
    assert asked[0][3] is None                                            # an unknown railcard is ignored
    assert "fares" not in journeys[1]                                     # buses only: no train fare


def test_the_fares_archive_is_committed_outside_the_render_disk():
    """Render mounts its persistent disk over data/: an archive there would be hidden."""
    import app.main as main
    archive = main._fares_archive()
    assert archive.exists() and archive.parent.name == "rail_fares" and "data" not in archive.relative_to(main.BASE_DIR).parts


def test_route_names_keep_operator_codes():
    from app.rail_fares import route_title
    assert route_title("XC ONLY") == "XC Only"
    assert route_title("AP LNR&WMR ONLY") == "AP LNR&WMR Only"
    assert route_title("NOT VIA BIRMINGHAM") == "Not Via Birmingham"


def test_station_board_departures_get_the_cheapest_single_to_where_they_go(monkeypatch):
    import app.main as main
    from app.rail_fares import cheapest_single
    fares = [{"name": "Anytime Day Single", "pence": 1520, "railcard_pence": 1010},
             {"name": "Off-Peak Day Return", "pence": 1240, "railcard_pence": 825},
             {"name": "Off-Peak Day Single", "pence": 1200, "railcard_pence": 795},
             {"name": "Advance Single", "pence": 500, "advance": True}]
    assert cheapest_single(fares) == {"name": "Off-Peak Day Single", "pence": 1200, "railcard_pence": 795}
    assert cheapest_single([{"name": "Off-Peak Return", "pence": 4390}]) is None

    asked = []

    class Fares:
        def ready(self):
            return True

        def between(self, a, b, on=None, railcard=None):
            asked.append((a, b, railcard))
            return fares

    class Planner:
        def station_by_name(self, name):
            return {"LEICESTER": "LEI", "HINCKLEY": "HNK"}.get(name)
    monkeypatch.setattr(main, "rail_fares", Fares())
    monkeypatch.setattr(main, "rail_planner", Planner())
    rows = [{"destination": "LEICESTER"}, {"destination": "LEICESTER"}, {"destination": "HINCKLEY"}, {"destination": "NOWHERE"}]
    main._board_fares("HNK", rows, "YNG")
    assert rows[0]["fare"] == {"name": "Off-Peak Day Single", "pence": 1200, "railcard_pence": 795, "railcard": "16-25 Railcard"}
    assert rows[1]["fare"] == rows[0]["fare"] and asked == [("HNK", "LEI", "YNG")]     # each destination asked once
    assert "fare" not in rows[2] and "fare" not in rows[3]                            # this station itself, or unknown


def test_station_pages_show_a_fare_on_each_departure():
    from app.seo_pages import _fare_note
    assert _fare_note({"fare": {"name": "Off-Peak Day Single", "pence": 1200}}) == " · from £12.00"
    assert _fare_note({}) == ""


def test_fares_between_two_stations_by_name(monkeypatch):
    from fastapi.testclient import TestClient
    import app.main as main

    class Fares:
        def ready(self):
            return True

        def between(self, a, b, on=None, railcard=None):
            return [{"name": "Off-Peak Single", "pence": 3140, "route": None, **({"railcard_pence": 2090} if railcard else {})}]

    class Planner:
        def station_by_name(self, name):
            return {"RUGBY": "RUG", "LONDON EUSTON": "EUS", "RUG": "RUG", "EUS": "EUS"}.get(name.upper())

        def _name(self, crs):
            return {"RUG": "Rugby", "EUS": "London Euston"}[crs]
    monkeypatch.setattr(main, "rail_fares", Fares())
    monkeypatch.setattr(main, "rail_planner", Planner())
    client = TestClient(main.app)
    body = client.get("/api/rail/fares", params={"origin": "Rugby", "destination": "LONDON EUSTON", "railcard": "YNG"}).json()
    assert body == {"from": "Rugby", "to": "London Euston", "from_crs": "RUG", "to_crs": "EUS", "railcard": "16-25 Railcard",
                    "tickets": [{"name": "Off-Peak Single", "pence": 3140, "route": None, "railcard_pence": 2090}]}
    assert "railcard" not in client.get("/api/rail/fares", params={"origin": "RUG", "destination": "EUS", "railcard": "nope"}).json()
    assert client.get("/api/rail/fares", params={"origin": "Atlantis", "destination": "EUS"}).status_code == 404
