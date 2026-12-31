"""Keep the official ORR figures current without a deploy.

Weekly: punctuality and cancellations (tables 3138 and 3124, four-weekly).
Each download is rebuilt to the same JSON the pages read, saved on the data
disk, and swapped in live. A failed or odd download keeps the figures already
in use. Station usage (yearly) is rebuilt by hand with scripts/orr.
"""
from __future__ import annotations

import csv
import io
import json
import re
import time
from pathlib import Path

import requests

PERFORMANCE_CSV = "https://dataportal.orr.gov.uk/umbraco/api/databricksreport/downloadcsv?contentId={id}"
HEADERS = {"User-Agent": "UKActivityRadar/1.5 (ORR open data)"}
_num = lambda v: float(v) if re.fullmatch(r"-?\d+(\.\d+)?", (v or "").strip()) else None


def _period(label: str) -> str:
    m = re.match(r"Apr (\d{4}) to Mar (\d{4}) \(Period (\d+)\)", label)
    return f"{m.group(1)}-{m.group(2)[2:]} P{int(m.group(3))}" if m else label


def build_performance(punct_csv: str, canc_csv: str) -> dict:
    rows: dict[str, dict] = {}
    for r in csv.DictReader(io.StringIO(punct_csv.lstrip("﻿"))):
        rows.setdefault(r["Operator"], {})[r["Time Period"]] = {
            "on_time": _num(r["On Time Within 59 Seconds"]), "within_3": _num(r["Time To 3"]),
            "within_15": _num(r["Time To 15"]), "on_time_year": _num(r["On Time Within 59 Seconds Maa"])}
    for r in csv.DictReader(io.StringIO(canc_csv.lstrip("﻿"))):
        rows.setdefault(r["National Or Operator"], {}).setdefault(r["Time Period"], {}).update(
            {"cancelled": _num(r["Periodic Cancellations Percentage"]),
             "cancelled_year": _num(r["Moving Annual Average Cancellations Percentage"])})
    operators = {}
    for name, periods in rows.items():
        keys = [k for k in periods if periods[k].get("on_time") is not None][-13:]
        if keys:
            operators[name] = [{"period": _period(k), **periods[k]} for k in keys]
    return {"source": "Office of Rail and Road, tables 3138 and 3124 (four-weekly railway periods)",
            "licence": "Open Government Licence v3.0", "operators": operators}


def refresh_performance(data_dir: Path, session=None) -> bool:
    session = session or requests.Session()
    punct = session.get(PERFORMANCE_CSV.format(id=1681), headers=HEADERS, timeout=60)
    canc = session.get(PERFORMANCE_CSV.format(id=1683), headers=HEADERS, timeout=60)
    punct.raise_for_status(); canc.raise_for_status()
    built = build_performance(punct.text, canc.text)
    if len(built["operators"]) < 15 or "Great Britain" not in built["operators"]:
        return False   # an odd download: keep what we have
    _save(data_dir / "operator_performance.json", built)
    from .. import seo_pages
    seo_pages._PERFORMANCE = built
    return True


def load_saved(data_dir: Path) -> None:
    """At start, prefer copies refreshed earlier over the bundled ones."""
    from .. import seo_pages
    for name, attr in (("operator_performance.json", "_PERFORMANCE"), ("station_usage.json", "_USAGE")):
        try:
            setattr(seo_pages, attr, json.loads((data_dir / name).read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue


def _save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)


def due(path: Path, days: float) -> bool:
    try:
        return time.time() - path.stat().st_mtime > days * 86400
    except OSError:
        return True
