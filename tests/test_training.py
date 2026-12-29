"""The coach's side of the Training tab."""
from datetime import date, datetime, timedelta
import asyncio

import pytest

from jarvis import coach, config, month, training
from jarvis.hub import Hub

TODAY = date.today()
MONDAY = TODAY - timedelta(days=TODAY.weekday())
ANSWERS = {"race": "Test Marathon", "date": (TODAY + timedelta(days=120)).isoformat(), "miles": 26.2, "goal": "Hit a time", "time": "4:30",
           "days": [1, 3, 5], "long_day": 5, "weekly": 18, "longest": 8, "injury": "", "push": "Balanced", "gym": "No", "notes": ""}


def workout(day, title="Easy run", miles=4.0, **more):
    return {"title": title, "kind": "workout", "start": day.isoformat(), "end": (day + timedelta(days=1)).isoformat(), "miles": miles, "notes": ""} | more


@pytest.fixture
def hub(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "HOME", tmp_path / "home")
    hub = Hub()
    hub.asked = []
    async def ask(text, **more): hub.asked.append((text, more)); return ""
    hub.ask = ask
    return hub


def program(hub, miles=20):
    hub.store.data["program"] = {"race": "Test Marathon", "race_date": ANSWERS["date"], "goal": "", "goal_minutes": None, "race_miles": 26.2,
                                 "weeks": [{"week_of": (MONDAY + timedelta(weeks=n)).isoformat(), "miles": miles, "long_run": 8, "focus": "Base"} for n in range(18)]}


async def test_builder_answers_reach_the_coach(hub):
    await hub.build_plan(ANSWERS)
    text, more = hub.asked[0]
    assert "Tuesday, Thursday, Saturday" in text and "4:30" in text and more["coaching"]
    assert hub.store.data["athlete"]["long_day"] == 5


@pytest.mark.parametrize("wrong", [{"date": "2020-01-01"}, {"date": "soon"}, {"days": [2]}, {"weekly": "lots"}])
async def test_bad_answers_are_explained(hub, wrong):
    await hub.build_plan(ANSWERS | wrong)
    assert not hub.asked and hub.log[-1]["who"] == "jarvis"


def test_changes_keep_what_was_not_mentioned(hub):
    old = hub.store.add([workout(TODAY + timedelta(days=1), "Tempo", 6)])[0]
    (_, new), = training.prepare(hub.store, [{"id": old["id"], "miles": 3}])
    assert new["title"] == "Tempo" and new["miles"] == 3 and new["start"] == old["start"]
    (_, moved), = training.prepare(hub.store, [{"id": old["id"], "start": (TODAY + timedelta(days=3)).isoformat()}])
    assert moved["end"] == (TODAY + timedelta(days=4)).isoformat()


def test_a_suggestion_cant_pile_on_miles(hub):
    program(hub, miles=20)
    next_week = MONDAY + timedelta(days=7)
    training.check_miles(hub.store, [], [workout(next_week, miles=20)])
    with pytest.raises(ValueError, match="the most is 23"):
        training.check_miles(hub.store, [], [workout(next_week, miles=20), workout(next_week + timedelta(days=2), miles=5)])


async def test_accepting_and_turning_down(hub):
    old = hub.store.add([workout(TODAY + timedelta(days=1), "Tempo", 6)])[0]
    new = {k: v for k, v in old.items() if k not in ("id", "done")} | {"title": "Easy run", "miles": 3}
    suggestion = {"id": "abc", "date": TODAY.isoformat(), "note": "Rest up.", "reason": "Low recovery", "changes": [{"old": old, "new": new}], "add": []}
    hub.store.data["suggestion"] = suggestion
    await training.answer(hub, "stale", True)
    assert hub.store.find(old["id"])["title"] == "Tempo"
    await training.answer(hub, "abc", False)
    assert hub.store.find(old["id"])["title"] == "Tempo" and hub.store.data["turned_down"][0]["what"] == ["Tempo"]
    hub.store.data["suggestion"] = suggestion
    await training.answer(hub, "abc", True)
    assert [(i["title"], i["miles"]) for i in hub.store.data["items"]] == [("Easy run", 3)]
    await training.answer(hub, "abc", True)  # a second click changes nothing
    assert len(hub.store.data["items"]) == 1


async def test_a_workout_changed_since_is_left_alone(hub):
    old = dict(hub.store.add([workout(TODAY + timedelta(days=1), "Tempo", 6)])[0])
    hub.store.data["suggestion"] = {"id": "abc", "date": TODAY.isoformat(), "note": "", "reason": "", "changes": [{"old": old, "new": None}], "add": []}
    hub.store.find(old["id"])["title"] = "Hills"
    await training.answer(hub, "abc", True)
    assert hub.store.data["items"][0]["title"] == "Hills"


async def test_typing_answers_the_open_question(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "HOME", tmp_path / "home")
    hub = Hub()
    task = asyncio.create_task(hub.ask_open("How did it feel?", choices=["Good", "Bad"]))
    await asyncio.sleep(0)
    assert hub.pending["open"]
    await hub.ask("Pretty rough honestly")
    assert await task == "Pretty rough honestly" and hub.log[-1] == {"who": "you", "text": "Pretty rough honestly"} | {k: v for k, v in hub.log[-1].items() if k not in ("who", "text")}


def test_hidden_cards_stay_hidden(hub):
    hub.hide("run 2026-01-01")
    assert "run 2026-01-01" in hub.store.data["hidden"]
    hub.store.data["suggestion"] = {"id": "a"}
    hub.hide("suggestion")
    assert hub.store.data["suggestion"] is None


def test_how_a_day_went():
    yesterday, plan = (TODAY - timedelta(days=1)).isoformat(), [workout(TODAY)]
    grade = lambda ran, day=yesterday: month._grade(plan, 4, ran, day, TODAY)
    assert [grade(4), grade(2), grade(0), grade(8), grade(0, TODAY.isoformat())] == ["good", "short", "missed", "over", ""]


def test_draft_uses_only_the_days_they_can_run(hub):
    program(hub, 20)
    hub.store.data["athlete"] = ANSWERS
    runs = [d for d, i in month.draft(hub.store.data, TODAY, None).items() if i.get("miles")]
    race_week = date.fromisoformat(ANSWERS["date"]) - timedelta(days=7)
    assert runs and {date.fromisoformat(d).weekday() for d in runs if date.fromisoformat(d) < race_week} <= {1, 3, 5}


def test_fitness_rises_with_training_and_form_drops():
    daily = [{"date": (TODAY - timedelta(days=n)).isoformat(), "minutes": 30 if n > 14 else 90, "avg_hr": 150, "miles": 3} for n in range(56)]
    points = coach.load({"garmin": {"activities": daily}, "strava": None, "whoop": None}, TODAY)
    assert points[-1]["fitness"] > points[-20]["fitness"] and points[-1]["form"] < 0 and len(points) <= 60
    both = coach.load({"garmin": {"activities": daily}, "strava": {"activities": daily}, "whoop": None}, TODAY)
    assert both == points  # the same run in two places counts once


def test_a_failed_check_soon_after_a_good_one_is_a_hiccup(hub):
    assert hub._status("mail", "failed") == "failed"
    hub.updated["mail"] = datetime.now().timestamp()
    assert hub._status("mail", "failed") == "connected" and hub._status("mail", "signed_out") == "signed_out"


async def test_looks_only_when_there_is_something_new(hub, monkeypatch):
    def never(*a, **k): raise AssertionError("asked Claude")
    monkeypatch.setattr(training, "ClaudeSDKClient", never)
    await training.look(hub)  # no plan
    program(hub)
    hub.store.data["coach_seen"] = {"date": TODAY.isoformat(), "key": training.moment(hub.store, TODAY), "count": 1}
    await training.look(hub)  # nothing new
    hub.store.data["coach_seen"] = {"date": TODAY.isoformat(), "key": "", "count": training.LOOKS_A_DAY}
    await training.look(hub)  # enough for today
