from datetime import date, datetime
import time

import pytest

from jarvis import canvas, config, files, garmin
from jarvis.brain import find_events
from jarvis.gate import Gate
from jarvis.store import Store, clean_item

CAL = "mcp__claude_ai_Google_Calendar__"
MAIL = "mcp__claude_ai_Gmail__"


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "HOME", tmp_path / "home")
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def item(kind="exam", title="BISC207 Exam 1", start="2027-02-10T10:00", end="2027-02-10T11:00", **kw):
    return clean_item({"kind": kind, "title": title, "start": start, "end": end, **kw})


def gate(answer=True):
    asked = []

    async def confirm(question, detail=""):
        asked.append((question, detail))
        return answer
    return Gate(Store(), confirm), asked


# --- gate: nothing changes without a yes ---

@pytest.mark.parametrize("tool", [CAL + "list_events", MAIL + "search_threads", MAIL + "get_thread", "WebSearch",
                                  "mcp__athletedata__garmin_get_sleep", "mcp__jarvis__get_dashboard"])
async def test_reading_needs_no_question(tool):
    g, asked = gate(False)
    assert await g.check(tool, {}) is None and not asked


@pytest.mark.parametrize("tool", [
    CAL + "create_event", CAL + "update_event", CAL + "delete_event", CAL + "respond_to_event", MAIL + "send_message",
    MAIL + "create_draft", MAIL + "trash_thread", MAIL + "update_message_labels", MAIL + "download_gmail_attachment",
    "mcp__athletedata__push_workout_to_watch", "mcp__other__get_and_delete", "mcp__other__frobnicate"])
async def test_changing_needs_a_yes(tool):
    g, asked = gate(False)
    assert await g.check(tool, {}) and len(asked) == 1
    g, _ = gate(True)
    assert await g.check(tool, {}) is None


@pytest.mark.parametrize("tool", ["Bash", "Write", "WebFetch"])
async def test_computer_tools_always_blocked(tool):
    g, asked = gate(True)
    assert await g.check(tool, {}) and not asked


async def test_approved_event_goes_through_once_and_only_as_shown():
    ok = {"summary": "BISC207 Exam 1", "startTime": "2027-02-10T10:00:00", "endTime": "2027-02-10T11:00:00"}
    g, asked = gate(False)
    g.approve_events([item()])
    assert await g.check(CAL + "create_event", ok | {"startTime": "2027-02-10T09:00:00"})
    assert await g.check(CAL + "create_event", ok | {"attendees": [{"email": "x@y.z"}]})
    assert "x@y.z" in asked[-1][0]
    n = len(asked)
    assert await g.check(CAL + "create_event", ok) is None and len(asked) == n
    assert await g.check(CAL + "create_event", ok) and len(asked) == n + 1


async def test_all_day_approval():
    g, asked = gate(False)
    g.approve_events([item(start="2027-02-10", end="2027-02-11")])
    args = {"summary": "BISC207 Exam 1", "startTime": "2027-02-10T00:00:00", "endTime": "2027-02-11T00:00:00", "allDay": True}
    assert await g.check(CAL + "create_event", args) is None and not asked


async def test_questions_name_the_real_event():
    g, asked = gate()
    g.store.data["calendar"] = [{"id": "e1", "title": "Dentist", "start": "2027-02-09T15:00", "end": "2027-02-09T16:00"}]
    await g.check(CAL + "delete_event", {"eventId": "e1"})
    await g.check(CAL + "update_event", {"eventId": "e1", "startTime": "2027-02-10T09:30:00"})
    await g.check(MAIL + "send_message", {"to": ["prof@udel.test"], "body": "Hi"})
    assert [q for q, _ in asked] == [
        "Delete Dentist, Tuesday, February 9 at 3 PM to 4 PM?",
        "Change Dentist, Tuesday, February 9 at 3 PM to 4 PM: move it to Wednesday, February 10 at 9:30 AM?",
        "Send the email on screen to prof@udel.test?"]
    assert "Hi" in asked[2][1]


# --- store ---

def test_dashboard():
    s = Store()
    s.add([item(), item("assignment", "Essay", "2027-02-04T23:59", ""), item("assignment", "Old", "2027-01-30", ""),
           item("workout", "Easy 4", "2027-02-03", "2027-02-04"), item("shift", "Shift", "2027-02-03T22:00", "2027-02-04T02:00")])
    s.data["calendar"] = [{"id": "g", "title": "bisc207 exam 1", "start": "2027-02-10T10:00", "end": "2027-02-10T11:00", "location": ""},
                          {"id": "h", "title": "CHEM Midterm", "start": "2027-02-08T09:00", "end": "2027-02-08T10:00", "location": ""}]
    d = s.dashboard(datetime(2027, 2, 3, 12))
    assert [(e["title"], e["days"]) for e in d["exams"]] == [("CHEM Midterm", 5), ("BISC207 Exam 1", 7)]
    assert [(i["title"], i["days"]) for i in d["due"]] == [("Old", -4), ("Essay", 1)]
    assert [e["title"] for e in d["week"][0]["events"]] == ["Easy 4", "Shift"]
    assert [e["title"] for e in d["week"][1]["events"]] == ["Shift"]  # runs past midnight
    assert [w["title"] for w in d["workouts"]] == ["Easy 4"]


def test_add_skips_duplicates_and_survives_restart():
    s = Store()
    assert len(s.add([item()])) == 1 and s.add([item(title="bisc207 exam 1")]) == []
    assert len(Store().data["items"]) == 1
    assert s.path.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("bad", [
    {"kind": "party", "title": "x", "start": "2027-02-10"}, {"kind": "exam", "title": " ", "start": "2027-02-10"},
    {"kind": "exam", "title": "x", "start": "Feb 10"}, {"kind": "exam", "title": "x", "start": "2027-02-10T10:00", "end": "2027-02-10T09:00"},
    {"kind": "exam", "title": "x", "start": "2027-02-10", "end": "2027-02-10T09:00"}])
def test_bad_items_rejected(bad):
    with pytest.raises(ValueError):
        clean_item(bad)


# --- canvas ---

ICS = b"""BEGIN:VCALENDAR
VERSION:2.0
PRODID:icalendar-ruby
BEGIN:VEVENT
UID:event-assignment-11
DTSTART:20270205T045900Z
DTEND:20270205T045900Z
SUMMARY:Lab Report 1 [26S-BISC207-010]
URL:https://canvas.test/calendar?x=1
END:VEVENT
BEGIN:VEVENT
UID:event-assignment-12
DTSTART;VALUE=DATE;VALUE=DATE:20270207
SUMMARY:Reading [ENGL110]
URL:javascript:alert(1)
END:VEVENT
BEGIN:VEVENT
UID:event-calendar-event-5
DTSTART:20270210T150000Z
DTEND:20270210T160000Z
SUMMARY:Midterm Exam [MATH241]
END:VEVENT
END:VCALENDAR
"""


def test_canvas_feed():
    a, b, c = sorted(canvas.read(ICS, date(2027, 2, 1)), key=lambda i: i["start"])
    assert (a["title"], a["course"], a["start"], a["kind"], a["end"]) == (
        "Lab Report 1", "26S-BISC207-010", "2027-02-04T23:59", "assignment", "")
    assert (b["start"], b["url"]) == ("2027-02-07", "")
    assert (c["kind"], c["start"], c["end"]) == ("exam", "2027-02-10T10:00", "2027-02-10T11:00")
    s = Store()
    s.data["canvas"] = [a, b, c]
    s.set_done(a["id"], True)
    s.data["canvas"] = canvas.read(ICS, date(2027, 2, 1))  # a refresh keeps the tick
    assert [i["done"] for i in s.dashboard(datetime(2027, 2, 3))["due"]] == [True, False]


def test_canvas_link_check():
    assert canvas.check_url(" webcal://udel.test/feeds/calendars/user_x.ics") == "https://udel.test/feeds/calendars/user_x.ics"
    for bad in ("http://udel.test/feeds/calendars/a.ics", "https://udel.test/courses", "file:///etc/passwd"):
        with pytest.raises(ValueError):
            canvas.check_url(bad)


# --- everything else ---

def test_find_events_in_any_wrapping():
    e = {"id": "a", "summary": "Class", "start": {"dateTime": "2027-02-03T15:00:00Z"}, "end": {"dateTime": "2027-02-03T16:00:00Z"}}
    import json
    out = find_events([{"type": "text", "text": json.dumps({"events": [e, {"id": "b", "start": {"date": "2027-02-04"}, "end": {"date": "2027-02-05"}}]})}])
    assert [(x["title"], x["start"]) for x in out] == [("Class", "2027-02-03T10:00"), ("(no title)", "2027-02-04")]
    assert find_events("not json") == []


def test_garmin_summary():
    run = lambda day, miles: {"startTimeLocal": f"{day} 07:00:00", "distance": miles * 1609.344, "duration": miles * 540,
                              "activityType": {"typeKey": "running"}, "activityName": "Run", "averageHR": 150}
    lift = {"startTimeLocal": "2027-02-02 18:00:00", "distance": None, "duration": 3000, "activityType": {"typeKey": "strength_training"}}
    out = garmin.summarize([run("2027-02-03", 5), run("2027-02-01", 3), run("2027-01-31", 8), lift], date(2027, 2, 3))
    assert out["weekly_miles"][-2:] == [{"week_of": "2027-01-25", "miles": 8.0}, {"week_of": "2027-02-01", "miles": 8.0}]
    assert out["longest_run_miles"] == 8 and out["activities"][0]["pace"] == "9:00/mi" and len(out["weekly_miles"]) == 8


def test_files_stay_in_their_folder():
    assert files.save("../../evil.txt", b"hello") == "evil.txt"
    assert "hello" in files.blocks("evil.txt")[0]["text"]
    for bad in ("run.sh", ".pdf"):
        with pytest.raises(ValueError):
            files.save(bad, b"")
    with pytest.raises(ValueError):
        files.blocks("../state.json")
