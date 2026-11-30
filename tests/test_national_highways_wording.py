"""Road names from National Highways read as ordinary words."""
from app.collectors.national_highways import _humanise


def test_datex_words_are_sentence_case_not_camel_case():
    # Shown live as "M69 — road Maintenance" and "M42 — construction Work".
    assert _humanise("roadMaintenance") == "Road maintenance"
    assert _humanise("constructionWork") == "Construction work"
    assert _humanise("J29 Lofthouse") == "J29 Lofthouse"
