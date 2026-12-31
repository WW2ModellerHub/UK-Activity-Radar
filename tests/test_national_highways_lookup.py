from app.collectors import national_highways as nh


def _old_first(obj, *names):
    for name in names:
        for value in (value for node in nh._walk(obj) for key, value in node.items()
                      if nh._norm(key) == nh._norm(name) and not isinstance(value, (dict, list))):
            text = str(value).strip()
            if text and text.lower() not in {"none", "null"}:
                return text
    return None


RECORD = {
    "d2:situationRecordCreationTime": "2026-12-01T09:00:00Z",
    "validity": {"validityTimeSpecification": {"overallStartTime": "2026-12-08T20:00:00Z", "overallEndTime": " null "}},
    "comment": [{"value": ""}, {"value": "Lane 1 closed"}, {"ns:Value": "second"}],
    "groupOfLocations": {"roadName": None, "locationForDisplay": {"latitude": 52.1, "longitude": -1.2}},
    "Road-Number": "M1",
}


def test_one_walk_per_lookup_gives_the_same_answers_in_the_same_priority():
    asks = [
        ("overallStartTime", "situationRecordCreationTime"),
        ("situationRecordCreationTime", "overallStartTime"),
        ("overallEndTime", "nothingHere"),
        ("value",),
        ("roadName", "roadNumber"),
        ("latitude",),
        ("missing",),
    ]
    for names in asks:
        assert nh._first(RECORD, *names) == _old_first(RECORD, *names), names
    assert nh._first(RECORD, "overallStartTime", "situationRecordCreationTime") == "2026-12-08T20:00:00Z"
    assert nh._first(RECORD, "roadName", "roadNumber") == "M1"
    assert nh._norm("ns:Road-Number") == "roadnumber" and nh._norm(7) == "7"
