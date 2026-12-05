"""Road names from National Highways read as ordinary words."""
from app.collectors.national_highways import _humanise


def test_datex_words_are_sentence_case_not_camel_case():
    # Shown live as "M69 — road Maintenance" and "M42 — construction Work".
    assert _humanise("roadMaintenance") == "Road maintenance"
    assert _humanise("constructionWork") == "Construction work"
    assert _humanise("J29 Lofthouse") == "J29 Lofthouse"


def test_planned_closures_are_fetched_every_15_minutes_and_incidents_every_poll():
    # Both every 60 s came to about 9 GB a day; roadworks change over hours.
    from types import SimpleNamespace
    from app.collectors.national_highways import NationalHighwaysCollector
    collector = NationalHighwaysCollector(SimpleNamespace(national_highways_include_planned=True), SimpleNamespace())
    asked = []
    collector._get = lambda kind: asked.append(kind) or []
    for minute in range(16):
        collector.fetch_once(now=minute * 60.0)
    assert asked.count("unplanned") == 16
    assert asked.count("planned") == 2                    # at 0 and at 15 minutes
