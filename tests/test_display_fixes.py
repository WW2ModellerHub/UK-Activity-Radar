"""Regression tests for display bugs seen on the live site.

* A flood alert (EA severity 3) was headlined "Flood warning: act now",
  because every flood carries category "Flood warning".
* A Cargolux 747 was labelled "Military / special-interest aircraft".
* Share pages showed airport codes as "Lhr → Edi" and negative heights.
* "No trains in view" stayed up over trains on a slow first load.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from app.collectors.adsb_lol import parse_interesting_aircraft_response
from app.share_card import card_lines

STATIC = Path(__file__).resolve().parents[1] / "app" / "static"
APP_JS = (STATIC / "app.js").read_text(encoding="utf-8")
SHARE_JS = (STATIC / "share.js").read_text(encoding="utf-8")

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def _js_function(source: str, name: str) -> str:
    """The source of one top-level `function name(...) {...}` in app.js."""
    start = source.index(f"function {name}(")
    depth, i = 0, source.index("{", start)
    while True:
        depth += {"{": 1, "}": -1}.get(source[i], 0)
        i += 1
        if depth == 0:
            return source[start:i]


def _run_node(script: str):
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30, check=True)
    return json.loads(out.stdout)


@needs_node
def test_flood_level_follows_the_ea_severity_number_not_the_category():
    code = _js_function(APP_JS, "floodLevel") + "\n" + _js_function(APP_JS, "eventLevel")
    cases = [
        {"kind": "event", "type": "flood", "category": "Flood warning", "status": "Flood Alert", "severity": "3"},
        {"kind": "event", "type": "flood", "category": "Flood warning", "status": "Flood Warning", "severity": "2"},
        {"kind": "event", "type": "flood", "category": "Flood warning", "status": "Severe Flood Warning", "severity": "1"},
        {"kind": "event", "type": "flood", "category": "Flood warning", "status": "Flood Alert"},
        {"kind": "event", "type": "flood", "category": "Flood warning", "status": "Flood Warning"},
    ]
    levels = _run_node(f"{code}\nconsole.log(JSON.stringify({json.dumps(cases)}.map(eventLevel)))")
    assert levels == ["minor", "major", "severe", "minor", "major"]


def test_flood_ranking_does_not_count_alerts_as_warnings():
    assert "a.type === 'flood' && /severe|warning/.test(text)" not in APP_JS
    assert "a.type === 'flood' && floodLevel(a) !== 'minor'" in APP_JS


def _row(**extra):
    row = {"hex": "4d0101", "lat": 51.6, "lon": -0.7, "seen_pos": 1, "alt_baro": 36000}
    row.update(extra)
    return {"ac": [row]}


def test_rare_airliner_is_not_called_military():
    vehicles, _ = parse_interesting_aircraft_response(_row(flight="CLX6697 ", t="B744", r="LX-VCV"))
    assert len(vehicles) == 1
    assert vehicles[0].operator == "Cargolux"
    assert "Military" not in (vehicles[0].subtitle or "")


def test_rare_airliner_with_unknown_operator_has_no_operator_label():
    vehicles, _ = parse_interesting_aircraft_response(_row(flight="ZZZ123", t="A388"))
    assert len(vehicles) == 1
    assert vehicles[0].operator is None


def test_military_flagged_aircraft_keeps_the_military_label():
    vehicles, _ = parse_interesting_aircraft_response(_row(flight="ZZZ999", t="C17", dbFlags=1))
    assert len(vehicles) == 1
    assert vehicles[0].operator == "Military / special-interest aircraft"


@pytest.mark.parametrize("feet, expected", [(-550, "Near ground level"), (40, "Near ground level"), (36000, "36,000 ft")])
def test_share_card_never_prints_a_negative_height(feet, expected):
    lines = card_lines({"type": "aircraft", "name": "EZY1", "altitude_ft": feet, "origin": "LHR", "destination": "EDI"})
    assert expected in json.dumps(lines)
    assert "-550" not in json.dumps(lines)
    assert lines["line"] == "LHR → EDI"


def test_share_page_keeps_airport_codes_and_clamps_height():
    assert re.search(r"\['aircraft','sar'\]\.includes\(payload\.type\)&&/\^\[A-Z0-9\]\{3,4\}\$/", SHARE_JS)
    assert "feet<100?'Near ground level'" in SHARE_JS


def test_nothing_in_view_is_rechecked_when_data_arrives():
    render = _js_function(APP_JS, "renderMap")
    assert "nothingInViewShowing()" in render and "scheduleNothingInView(" in render
    sync = _js_function(APP_JS, "syncNothingInView")
    assert "activities.length&&" in sync
