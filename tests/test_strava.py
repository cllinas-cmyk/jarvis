from datetime import date, datetime, timedelta, timezone
import csv
import io
import json
import os
import zipfile

import pytest

from jarvis import coach, config, strava
from jarvis.hub import REVIEW, Hub
from jarvis.tools import make_tools

HEAD = ["Activity ID", "Activity Date", "Activity Name", "Activity Type", "Activity Description", "Elapsed Time", "Distance",
        "Max Heart Rate", "Activity Private Note", "Elapsed Time", "Moving Time", "Distance", "Average Speed", "Elevation Gain", "Average Heart Rate"]


def export(rows, head=HEAD) -> bytes:
    """rows: (local time, name, type, miles, minutes, heart rate). The first Distance is in the user's own units."""
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(head)
    for n, (when, name, kind, miles, minutes, hr) in enumerate(rows):
        utc, secs, meters = when.astimezone(timezone.utc), minutes * 60, miles * 1609.344
        w.writerow([n, f"{utc:%b} {utc.day}, {utc:%Y}, {utc:%I:%M:%S %p}".replace(", 0", ", "), name, kind, "secret, multi\nline", int(secs) + 30,
                    f"{miles:,.2f}", "", "secret", secs + 30, secs, meters, meters / secs, "10", hr or ""])
    return out.getvalue().encode()


def at(day, hour=7):
    return datetime(day.year, day.month, day.day, hour).astimezone()


TODAY = date(2027, 1, 20)


def test_reads_the_archive_in_any_shape(tmp_path):
    data = export([(at(date(2026, 5, 3), 21), "Half, finally", "Run", 13.11, 118, 168), (at(date(2026, 5, 1)), "Loop", "Ride", 20, 70, None)])
    with zipfile.ZipFile(tmp_path / "export_123.zip", "w") as z:
        z.writestr("activities.csv", data)
        z.writestr("routes/activities.csv/x.gpx", "no")
    got = strava.find(tmp_path)
    run = got["activities"][1]
    assert (run["date"], run["miles"], run["minutes"], run["elapsed"], run["avg_hr"]) == ("2026-05-03", 13.11, 118, 118.5, 168)
    assert "secret" not in json.dumps(got) and got["through"] == date.today().isoformat() or got["through"] >= "2026-05-03"
    folder = tmp_path / "unpacked" / "export_9"
    folder.mkdir(parents=True)
    (folder / "activities.csv").write_bytes(data)
    assert len(strava.find(tmp_path / "unpacked")["activities"]) == 2
    one = [i for i, h in enumerate(HEAD) if not (h == "Distance" and i == 6)]
    single = "\n".join(",".join(r[i].replace(",", "") if n else r[i] for i in one) for n, r in enumerate(csv.reader(io.StringIO(data.decode()))) if n == 0)
    assert strava.parse(b"\xef\xbb\xbf" + data)["activities"] and "Distance" in single


def test_archive_problems_are_explained(tmp_path):
    with pytest.raises(ValueError, match="don't see it"):
        strava.find(tmp_path)
    (tmp_path / "activities.csv").write_text("Activity Type,Date\nRunning,x\n")  # Garmin's file has the same name
    with pytest.raises(ValueError, match="English"):
        strava.find(tmp_path)
    (tmp_path / "strava.zip").write_bytes(b"half a download")
    os.utime(tmp_path / "activities.csv", (1, 1))
    with pytest.raises(ValueError, match="finish downloading"):
        strava.find(tmp_path)


@pytest.mark.parametrize("text", ["Jun 1, 2019, 6:23:08 PM", "1 Jun 2019, 18:23:08", "Jun 1, 2019, 6:23:08\u202fPM", "2019-06-01 18:23:08"])
def test_dates(text):
    assert strava._when(text) == datetime(2019, 6, 1, 18, 23, 8, tzinfo=timezone.utc)


def run(day, miles, pace=10.0, **k):
    return {"date": day.isoformat(), "type": "run", "name": "", "miles": miles, "minutes": miles * pace, "elapsed": miles * pace, "avg_hr": None} | k


def base(**k):
    return {"items": [], "program": None, "garmin": None, "whoop": None, "strava": None, "checkins": []} | k


def test_history_and_fitness():
    d = lambda n: TODAY - timedelta(days=n)
    ran = [run(d(n), 4) for n in range(300, 230, -3)] + [run(d(229), 9), run(d(228), 9), run(d(227), 9)]  # jumped, then stopped
    ran += [run(d(n), 5, 10.5, avg_hr=150) for n in range(120, 43, -3)] + [run(d(n), 5, 10.0, avg_hr=150) for n in range(40, 0, -3)]
    ran += [run(d(60), 13.15, 9.0, name="Fall Half"), run(d(50), 6, 3.0, name="actually a bike ride")]
    ran.sort(key=lambda r: r["date"])
    h = coach.history(ran, TODAY)
    assert h["best_times"]["half marathon"]["time"] == "1:58:21" and h["longest_ever"]["name"] == "Fall Half"
    assert h["breaks"][-1]["miles_had_jumped"] and h["breaks"][-1]["days_off"] > 90
    assert h["heart_rate_trend"].startswith("5% more")
    f = coach.fitness(ran, TODAY)
    assert f["based_on"]["name"] == "Fall Half" and f["marathon_estimate"] == ["4:05:57", "4:21:42"]
    assert f["paces_per_mile"]["tempo"].startswith("8:4") or f["paces_per_mile"]["tempo"].startswith("8:3")
    assert coach.fitness([], TODAY) is None and coach.history([], TODAY) is None


def test_old_copy_is_unknown_not_rest():
    ran = [run(TODAY - timedelta(days=n), 5) for n in range(80, 20, -2)]
    data = base(strava={"activities": ran, "through": (TODAY - timedelta(days=20)).isoformat()})
    r = coach.report(data, TODAY)
    assert r["usual_weekly_miles"] > 15 and r["data_ends"] == "2026-12-31" and r["last_7_days_miles"] is None and not r["flags"]
    data["checkins"] = [{"date": "2027-01-19", "effort": 4, "miles": 6, "pain": ""}]  # telling Jarvis fills the gap
    r = coach.report(data, TODAY)
    assert r["last_7_days_miles"] == 6 and r["data_ends"] is None
    data["garmin"] = {"activities": [run(TODAY, 3) | {"type": "running"}], "read_on": "x"}
    assert coach.runs_by_day(data)["2027-01-20"] == 3 and "2027-01-19" not in coach.runs_by_day(data)


def test_same_run_in_two_places_counts_once():
    data = base(strava={"activities": [run(TODAY, 5.02)], "through": TODAY.isoformat()}, garmin={"activities": [run(TODAY, 5) | {"type": "running"}]})
    assert coach.runs_by_day(data) == {TODAY.isoformat(): 5}


def test_pain_and_hard_weeks_are_remembered():
    feel = lambda n, effort, pain="": {"date": (TODAY - timedelta(days=n)).isoformat(), "effort": effort, "pain": pain, "miles": 0}
    text = lambda c: " ".join(coach.report(base(checkins=c), TODAY)["flags"])
    assert "left shin" in text([feel(2, 5, "left shin")])
    assert "left shin" not in text([feel(4, 5, "left shin"), feel(1, 4)])  # the latest one was fine
    assert "all felt hard" in text([feel(5, 8), feel(3, 9), feel(1, 8)])


@pytest.fixture
def hub(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "HOME", tmp_path / "home")
    h = Hub()
    h.push = lambda: None
    return h


async def test_checkin_and_notice(hub):
    today = date.today()
    hub.store.data["strava"] = {"activities": [run(today, 6.2, 9.5)], "through": today.isoformat()}
    ask = lambda: [n for n in hub.notices(hub.store.dashboard()) if n["label"] == "Tell my coach"]
    assert "6.2 miles at 9:30 a mile today" in ask()[0]["text"]
    tools = {t.name: t for t in make_tools(hub)}
    await tools["save_checkin"].handler({"date": today.isoformat(), "effort": 6, "notes": "Legs heavy"})
    assert not ask() and hub.store.data["checkins"][0]["notes"] == "Legs heavy"
    with pytest.raises(ValueError):
        await tools["save_checkin"].handler({"date": (today + timedelta(days=3)).isoformat(), "effort": 6})
    found = json.loads((await tools["past_runs"].handler({"first": "2020-01-01", "last": today.isoformat(), "min_miles": 6}))["content"][0]["text"])
    assert found["count"] == 1


async def test_connecting_from_downloads(hub, monkeypatch, tmp_path):
    (tmp_path / "activities.csv").write_bytes(export([(at(date.today()), "Run", "Run", 5, 50, 150)]))
    find = strava.find
    monkeypatch.setattr(strava, "find", lambda: find(tmp_path))
    hub.store.data["items"] = [{"id": "a", "kind": "workout", "title": "Easy", "start": date.today().isoformat(), "end": "", "miles": 5, "done": False, "notes": "", "course": ""}]
    await hub.connect_strava()
    assert hub.strava_summary()["runs"] == 1 and hub.store.data["items"][0]["done"] and "strava" not in hub.notes
    json.dumps(hub.snapshot())
    monkeypatch.setattr(strava, "find", lambda: find(tmp_path / "nowhere"))
    await hub.connect_strava()
    assert "don't see it" in hub.notes["strava"] and hub.strava_summary()["runs"] == 1  # keeps the old copy


def test_goal_check():
    ran = [run(TODAY - timedelta(days=20), 13.11, 9.0)]
    program = {"race": "M", "race_date": "2027-05-02", "goal": "", "weeks": [], "race_miles": 26.2188}
    check = lambda minutes: coach.report(base(strava={"activities": ran, "through": TODAY.isoformat()}, program=program | {"goal_minutes": minutes}), TODAY)["goal_check"]
    assert "within reach" in check(270) and "stretch" in check(250) and "faster than" in check(200)
