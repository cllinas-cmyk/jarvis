from datetime import date, timedelta

from jarvis import coach, config, month
from jarvis.store import Store

TODAY = date(2027, 1, 13)  # a Wednesday


def store_with(tmp_path, monkeypatch, weeks=((14, 6), (30, 12), (45, 18), (8, 3)), race="2027-02-07"):
    monkeypatch.setattr(config, "HOME", tmp_path)
    s = Store()
    s.data["program"] = {"race": "the marathon", "race_date": race, "goal": "Finish", "race_miles": 26.2,
                         "weeks": [{"week_of": (date(2027, 1, 11) + timedelta(weeks=n)).isoformat(), "miles": m, "long_run": l, "focus": ""} for n, (m, l) in enumerate(weeks)]}
    return s


def pages(s):
    return {d["date"]: d for d in month.days(s, TODAY, coach.report(s.data, TODAY))}


def test_page_starts_on_a_sunday():
    for d in (date(2027, 1, 13), date(2026, 2, 28), date(2026, 11, 1), date(2028, 2, 29)):
        first = month.first_day(d)
        assert first.weekday() == 6 and first <= d.replace(day=1) < first + timedelta(days=7)


def test_draft_adds_up_to_the_plan(tmp_path, monkeypatch):
    s = store_with(tmp_path, monkeypatch)
    plan = month.draft(s.data, TODAY, {"easy": "10:00 to 11:00"})
    for start, miles, long in ((date(2027, 1, 18), 30, 12), (date(2027, 1, 25), 45, 18)):
        week = [plan[(start + timedelta(days=n)).isoformat()] for n in range(7)]
        assert sum(w["miles"] or 0 for w in week) == miles and max(w["miles"] or 0 for w in week) == long
        assert week[6]["title"] == f"Long run {long} mi" and "eating" in week[6]["notes"] and week[0]["title"] == "Rest"
    race_week = {d: p for d, p in plan.items() if d >= "2027-02-01"}
    assert race_week["2027-02-07"]["title"] == "Race day: the marathon" and race_week["2027-02-06"]["title"] == "Rest"
    assert sum(p["miles"] or 0 for d, p in race_week.items() if d != "2027-02-07") == 8
    assert min(plan) == "2027-01-13" and "10:00 to 11:00" in plan["2027-01-17"]["notes"]  # nothing for days gone by


def test_the_coach_replaces_the_draft(tmp_path, monkeypatch):
    s = store_with(tmp_path, monkeypatch)
    s.add([{"kind": "workout", "title": "Hills", "start": "2027-01-19T07:00", "end": "2027-01-19T08:00", "miles": 5}])
    plan = month.draft(s.data, TODAY, None)
    assert not [d for d in plan if "2027-01-18" <= d <= "2027-01-24"] and "2027-01-26" in plan
    s.data["program"] = None
    assert month.draft(s.data, TODAY, None) == {}


def test_every_kind_of_thing_on_its_day(tmp_path, monkeypatch):
    s = store_with(tmp_path, monkeypatch, race="2027-05-02")
    s.data["calendar"] = [{"id": "a", "title": "Trip", "start": "2027-01-15", "end": "2027-01-18"},
                          {"id": "b", "title": "Late show", "start": "2027-01-20T22:00", "end": "2027-01-21T01:00"},
                          {"id": "c", "title": "Midnight end", "start": "2027-01-22T20:00", "end": "2027-01-23T00:00"}]
    s.data["canvas"] = [{"id": "canvas:1", "kind": "assignment", "title": "Essay", "start": "2027-01-14T23:59"}]
    s.data["whoop"] = {"activities": [{"date": "2027-01-10", "type": "running", "miles": 5, "strain": 9, "avg_hr": 150}, {"date": "2027-01-11", "type": "yoga", "miles": 0, "length": 60, "strain": 3}],
                       "days": [{"date": "2027-01-11", "recovery": 53}]}
    p = pages(s)
    on = lambda day: [e["title"] for e in p[day]["events"] if e["kind"] != "workout"]
    assert on("2027-01-15") == on("2027-01-17") == ["Trip"] and on("2027-01-18") == []
    assert on("2027-01-20") == on("2027-01-21") == ["Late show"] and on("2027-01-23") == [] and on("2027-01-14") == ["Essay"]
    assert p["2027-01-10"]["did"][0]["title"] == "Ran 5 mi" and p["2027-01-11"]["did"][0]["title"] == "Yoga" and p["2027-01-11"]["recovery"] == 53
    assert "2027-05-31" in p and list(p)[0] == "2026-12-27"
