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
    ]
    rte = ["RR" + "01000" + "31122999" + "22062020" + "23062020" + ".               ",
           "RR" + "00024" + "31122999" + "22092026" + "10102022" + "LNR & WMR ONLY  " + "LNR & WMR ONLY"]
    path = tmp_path / "RJFAF952.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("RJFAF952LOC.txt", "\r\n".join(loc) + "\r\n")
        archive.writestr("RJFAF952FFL.txt", "\r\n".join(ffl) + "\r\n")
        archive.writestr("RJFAF952RTE.txt", "\r\n".join(rte) + "\r\n")
        archive.writestr("RJFAF952FSC.txt", "")
    return path


def test_walk_up_fares_between_two_stations(tmp_path):
    zip_path = _distribution(tmp_path)
    assert build(zip_path, tmp_path / "fares.sqlite") == 5          # adult walk-up only (an expired one is kept, skipped by date)
    fares = RailFares(zip_path, tmp_path / "fares.sqlite")
    assert fares.ready()
    on = date(2026, 11, 29)
    assert fares.between("HNK", "LEI", on) == [
        {"name": "Anytime Day Single", "pence": 1520, "route": None},
        {"name": "Anytime Day Return", "pence": 1580, "route": None},
        {"name": "Off-Peak Day Single", "pence": 1200, "route": None}]
    assert fares.between("LEI", "HNK", on)[0]["pence"] == 1520           # a reversible flow works both ways
    # A station prices as its fare group: Euston is in London Terminals.
    assert fares.between("NUN", "EUS", on) == [{"name": "Off-Peak Return", "pence": 4390, "route": "Lnr & Wmr Only"}]
    assert fares.between("EUS", "NUN", on) == []                          # that flow is one way only
    assert fares.between("HNK", "XXX", on) == [] and fares.between("HNK", "HNK", on) == []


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
    fares = [{"name": "Anytime Day Single", "pence": 1520, "route": None}, {"name": "Off-Peak Day Single", "pence": 1200, "route": None}]
    page = route_page("https://x.test", frm, to, {"trains": []}, fares=fares)
    assert "<h2>Hinckley to Leicester train fares</h2>" in page
    assert "<td>Off-Peak Day Single</td><td class=time>£12.00</td>" in page
    assert "fares from £12.00" in page and "times, fares and journey time" in page
    assert "How much is the train from Hinckley to Leicester?" in page
    assert "From £12.00 (Off-Peak Day Single, adult, standard class, bought on the day)." in page


def test_a_journey_gets_one_through_fare_for_its_trains(monkeypatch):
    import app.main as main
    asked = []

    class Fares:
        def between(self, a, b, on=None):
            asked.append((a, b, on))
            return [{"name": "Off-Peak Day Single", "pence": 1200, "route": None}]
    monkeypatch.setattr(main, "rail_fares", Fares())
    journeys = [{"legs": [
        {"mode": "bus", "route": "158", "from": "Barwell", "to": "Hinckley"},
        {"mode": "train", "from": "Hinckley", "to": "Nuneaton", "from_crs": "HNK", "to_crs": "NUN", "departs": "2026-12-01T10:38:00+00:00"},
        {"mode": "train", "from": "Nuneaton", "to": "Coventry", "from_crs": "NUN", "to_crs": "COV", "departs": "2026-12-01T10:57:00+00:00"}]},
        {"legs": [{"mode": "bus", "route": "48", "from": "Hinckley", "to": "Coventry"}]}]
    main._add_train_fares(journeys)
    assert asked == [("HNK", "COV", date(2026, 12, 1))]                  # first station to last, one ticket
    assert journeys[0]["fares"] == {"from": "Hinckley", "to": "Coventry", "tickets": [{"name": "Off-Peak Day Single", "pence": 1200, "route": None}]}
    assert "fares" not in journeys[1]                                     # buses only: no train fare


def test_the_fares_archive_is_committed_outside_the_render_disk():
    """Render mounts its persistent disk over data/: an archive there would be hidden."""
    import app.main as main
    archive = main._fares_archive()
    assert archive.exists() and archive.parent.name == "rail_fares" and "data" not in archive.relative_to(main.BASE_DIR).parts
