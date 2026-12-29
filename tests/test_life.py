"""Real browser against pretend sites, and stand-ins for the Mac's own apps."""
import asyncio
from datetime import date, datetime, timedelta
import json
import sqlite3
from urllib.parse import parse_qs, urlsplit

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

from jarvis import browser as browser_module
from jarvis import canvas_site, coach, config, macapps, whoop
from jarvis.gate import Gate
from jarvis.hub import Hub
from jarvis.store import Store
from jarvis.tools import make_tools


@pytest.fixture
async def hub(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "HOME", tmp_path / "home")
    monkeypatch.setattr(browser_module, "ALLOW_HTTP", True)
    h = Hub()
    h.asked, h.reply = [], True
    async def ask(question, **card):
        h.asked.append((question, card))
        return h.reply
    h._ask_user = ask
    h.push = lambda: None
    yield h
    await h.browser.close()


@pytest.fixture
def call(hub):
    tools = {t.name: t for t in make_tools(hub)}
    async def run(tool_name, **args):
        out = (await tools[tool_name].handler(args))["content"]
        return out if len(out) > 1 else out[0]["text"]
    return run


# --- a pretend Canvas and work site, both needing a session cookie

SOON = (datetime.now() + timedelta(days=9)).strftime("%Y-%m-%dT23:59:00Z")


async def school():
    hits = []
    inside = lambda r: r.cookies.get("session") == "yes"

    async def api(request):
        hits.append((request.method, request.path))
        if not inside(request):
            return web.json_response({}, status=401)
        found = {
            "/api/v1/users/self": {"id": 1},
            "/api/v1/courses": [{"id": 7, "course_code": "26F-CHEM103-010", "syllabus_body": '<a href="/courses/7/files/55">Syllabus</a>'},
                                {"id": 8, "course_code": "Seminar", "syllabus_body": "word " * 80},
                                {"id": 9, "course_code": "OLD101", "term": {"end_at": "2020-01-01T00:00:00Z"}}],
            "/api/v1/courses/7/assignments": [{"id": 3, "name": "Lab 1", "due_at": SOON, "html_url": "https://x.test/3"}, {"id": 4, "name": "No date"}],
            "/api/v1/courses/7/files/55": {"display_name": "Syl.PDF", "url": f"http://{request.host}/dl", "size": 9}}.get(request.path, [])
        return web.Response(text="while(1);" + json.dumps(found), content_type="application/json")

    async def shifts(request):
        if not inside(request):
            raise web.HTTPFound(f"http://localhost:{request.url.port}/login")
        week = request.query.get("week", "1")
        return web.Response(content_type="text/html", text=f"<title>Shifts</title><p>Week {week}: Fri 5 PM to 9 PM</p>"
                            "<button onclick=\"location='?week=2'\">Next week</button><a href='/shifts/drop'>Drop shift</a><a href='/shifts/more'>Details</a>")

    async def login(request):
        r = web.Response(text="<p>Signed in</p>", content_type="text/html")
        r.set_cookie("session", "yes")
        return r
    app = web.Application()
    app.add_routes([web.get("/login", login), web.get("/shifts", shifts), web.get("/shifts/more", shifts), web.get("/dl", lambda r: _pdf()), web.route("*", "/api/{x:.*}", api)])
    server = TestServer(app)
    await server.start_server()
    return server, hits


async def _pdf():
    return web.Response(body=b"%PDF-1.4 fake")


async def sign_in(hub, url):
    """What the user does in the window, without needing a screen: visit the page that sets the cookie."""
    async with hub.browser.lock:
        await hub.browser._open(headed=False)
        page = await hub.browser.context.new_page()
        await page.goto(url)
        await hub.browser._keep_cookies()
        await hub.browser._close()  # loses session cookies, as closing the window does


async def test_canvas_through_your_sign_in(hub):
    server, hits = await school()
    base = f"http://127.0.0.1:{server.port}"
    hub.store.data["canvas_site"] = base
    await hub.refresh_canvas()
    assert "signed you out" in hub.canvas_error
    await sign_in(hub, base + "/login")
    await hub.refresh_canvas()
    assert hub.canvas_error == ""
    [lab] = hub.store.data["canvas"]
    assert (lab["id"], lab["course"], lab["title"]) == ("canvas:event-assignment-3", "CHEM103", "Lab 1")
    assert hub.new_syllabi() == ["CHEM103 syllabus.pdf", "Seminar syllabus.html"]
    assert {m for m, _ in hits} == {"GET"} and not any(w in p for _, p in hits for w in ("quiz", "grade", "conversation"))
    [note] = hub.notices(hub.store.dashboard())
    assert "2 syllabi" in note["text"]
    await server.close()


async def test_work_site(hub, call):
    server, _ = await school()
    base = f"http://127.0.0.1:{server.port}"
    hub.store.data["sites"] = [{"name": "Work", "url": base + "/shifts", "hosts": ["127.0.0.1"], "work": True}]
    with pytest.raises(ValueError, match="signed out"):
        await call("open_site", name="work")
    await sign_in(hub, base + "/login")
    text, image = await call("open_site", name="work")
    assert "Fri 5 PM" in text["text"] and image["mimeType"] == "image/jpeg" and not hub.asked
    text, _ = await call("click_on_site", name="work", text="Next week")
    assert "Week 2" in text["text"] and "Next week" in hub.asked[0][0]
    with pytest.raises(ValueError, match="only reads"):
        await call("click_on_site", name="work", text="Drop shift")
    with pytest.raises(ValueError, match="isn't on this site"):
        await call("open_site", name="work", url="https://evil.test/?q=secret")
    await call("open_site", name="work", url=base + "/shifts/more")  # a link it saw
    assert len(hub.asked) == 1
    hub.reply = False
    assert "said no" in await call("open_site", name="work", url=base + "/shifts/drop")
    await server.close()


async def test_whoop_connects_through_your_own_browser(hub, monkeypatch):
    opened, sent = [], {}
    hub.open_url = opened.append
    async def nothing(force=False): pass
    monkeypatch.setattr(hub, "refresh_training", nothing)
    class Reply:
        ok = False
        def raise_for_status(self):
            if not self.ok: raise whoop.requests.HTTPError()
        def json(self): return {"access_token": "a", "refresh_token": "r", "expires_in": 3600}
    monkeypatch.setattr(whoop.requests, "post", lambda url, data, timeout: sent.update(data) or Reply())

    async def answer(extra):
        await hub.connect_whoop("id", "s3cret")
        assert hub.snapshot()["whoop_waiting"] and "whoop" not in hub.notes
        asked = parse_qs(urlsplit(opened[-1]).query)
        assert asked["redirect_uri"] == ["https://localhost/whoop"] and "s3cret" not in opened[-1]
        await hub.finish_whoop(f" {whoop.REDIRECT}?{extra}&state={asked['state'][0]}\n")
        return hub.notes.get("whoop")
    assert "Grant" in await answer("error=access_denied")
    assert "ticked" in await answer("error=invalid_scope")
    await hub.finish_whoop("https://localhost/whoop")
    assert "right address" in hub.notes["whoop"] and whoop.waiting()
    await hub.finish_whoop(whoop.REDIRECT + "?code=abc&state=wrong")
    assert "didn't start here" in hub.notes["whoop"] and not sent
    assert "didn't accept" in await answer("code=old") and not whoop.connected()
    Reply.ok = True
    assert await answer("code=abc&scope=offline%20read%3Asleep") is None
    assert sent["code"] == "abc" and whoop.connected() and not whoop.waiting() and "s3cret" not in json.dumps(hub.snapshot())


def whoop_day(n, start, score, state="SCORED"):
    """One WHOOP day: asleep at 11 PM Eastern on `start`, awake eight hours later."""
    slept, woke = f"{start}T04:00:00.000Z", f"{start}T12:00:00.000Z"
    return ({"id": n, "start": slept, "timezone_offset": "-05:00", "score": {"strain": 8.44}},
            {"cycle_id": n, "sleep_id": f"s{n}", "created_at": woke, "score_state": state} | ({"score": {"recovery_score": score, "hrv_rmssd_milli": 40.4, "resting_heart_rate": 52.0}} if state == "SCORED" else {}),
            {"id": f"s{n}", "nap": False, "start": slept, "end": woke, "timezone_offset": "-05:00",
             "score": {"stage_summary": {"total_in_bed_time_milli": 28800000, "total_awake_time_milli": 3600000}, "sleep_performance_percentage": 80}})


def test_whoop_numbers():
    jog = {"start": "2027-01-05T02:00:00.000Z", "end": "2027-01-05T02:45:00.000Z", "timezone_offset": "-05:00", "sport_name": "running",
           "score": {"distance_meter": 8046.72, "strain": 11.23, "average_heart_rate": 150, "max_heart_rate": 171, "kilojoule": 2092}}
    lift = jog | {"start": "2027-01-05T22:00:00.000Z", "end": "2027-01-05T23:10:00.000Z", "sport_name": "weightlifting_msk", "score": {"strain": 6}}
    nap = {"id": "nap", "nap": True, "start": "2027-01-05T19:00:00.000Z", "end": "2027-01-05T19:30:00.000Z", "score": {}}
    days = [whoop_day(1, "2027-01-03", 3), whoop_day(3, "2027-01-05", 53), whoop_day(2, "2027-01-04", 88)]  # in no useful order
    cycles, recovery, sleep = map(list, zip(*days))
    out = whoop.summarize(cycles, recovery, [nap, *sleep], [jog, lift])
    assert out["recovery"]["recovery"] == 53 and out["read_on"] == "2027-01-05" and out["sleep_hours"] == 7 and out["recovery"]["strain"] == 8.4
    assert [(d["date"], d["recovery"]) for d in out["days"]] == [("2027-01-05", 53), ("2027-01-04", 88), ("2027-01-03", 3)]
    assert [(a["type"], a["date"], a["length"], a["miles"], a["calories"]) for a in out["activities"]] == [
        ("weightlifting", "2027-01-05", 70, 0.0, 0), ("running", "2027-01-04", 45, 5.0, 500)]
    # Last night isn't scored yet: say nothing for today instead of passing off an old number
    cycles, recovery, sleep = map(list, zip(*days, whoop_day(4, "2027-01-06", 0, "PENDING_SCORE")))
    late = whoop.summarize(cycles, recovery, sleep, [])
    assert late["recovery"] is None and late["read_on"] is None and len(late["days"]) == 3
    assert whoop.summarize([], [], [], [])["days"] == []


# --- coaching

def weeks(*miles, start=date(2027, 1, 4)):
    return [{"week_of": (start + timedelta(weeks=n)).isoformat(), "miles": m, "long_run": round(m * .4), "focus": ""} for n, m in enumerate(miles)]


def test_program_rules():
    today = date(2027, 1, 1)
    good = weeks(16, 18, 20, 15, 22, 24, 26, 20, 28, 30, 21, 12)
    race = "2027-03-28"
    assert coach.check_program(race, good, 15, today) == []
    assert "jumps" in coach.check_program("2027-01-17", weeks(16, 30), 15, today)[0]
    assert "easier week" in " ".join(coach.check_program("2027-02-07", weeks(16, 17, 18, 19, 20), 15, today))
    assert "week 1" in coach.check_program("2027-01-10", weeks(40), 15, today)[0]
    assert "taper" in " ".join(coach.check_program(race, good[:-1] + weeks(29, start=date(2027, 3, 22)), 15, today))
    assert "Monday" in coach.check_program(race, weeks(16, start=date(2027, 1, 5)), 15, today)[0]


def workout(day, miles, title="Run", **extra):
    return {"id": title, "kind": "workout", "title": title, "course": "", "start": day, "end": "", "notes": "", "miles": miles, "done": False, **extra}


def test_report_and_ticking_off():
    today = date(2027, 1, 20)
    ran = lambda d, m: {"date": d, "type": "running", "miles": m}
    data = {"items": [workout("2027-01-18", 5, "Easy"), workout("2027-01-17", 10, "Long run"), workout("2027-01-20", 6, "Tempo")], "program": None,
            "garmin": {"activities": [ran("2027-01-18", 4.8), ran("2027-01-19", 12), ran("2026-12-28", 12), ran("2027-01-05", 12)], "read_on": "2027-01-20", "last_night": {"sleep_hours": 7}},
            "whoop": {"activities": [ran("2027-01-18", 4.7)], "recovery": {"recovery": 20, "hrv": 30}, "sleep_hours": 5, "read_on": "2027-01-20"}}
    assert coach.mark_done(data) and data["items"][0]["done"] and not data["items"][1]["done"]
    r = coach.report(data, today)
    assert r["last_7_days_miles"] == 16.8 and r["usual_weekly_miles"] == 6
    text = " ".join(r["flags"])
    assert "20%" in text and "5 hours" in text and "Long run" in text and "usually run about 6" in text
    data["whoop"]["read_on"] = "2027-01-19"  # yesterday's recovery says nothing about today
    assert "20%" not in " ".join(coach.report(data, today)["flags"])


async def test_adjusting_updates_the_calendar_once(hub, call):
    [w] = hub.store.add([workout("2027-01-20", 8, "Long run") | {"end": "2027-01-21"}])
    hub.store.data["calendar"] = [{"id": "ev1", "title": "Long run", "start": "2027-01-20", "end": "2027-01-21"}]
    async def quiet(): pass
    out = json.loads(await call("adjust_workouts", reason="Low recovery.", changes=[{"id": w["id"], "title": "Easy run", "miles": 4}]))
    assert out["calendar"]["delete_event ids"] == ["ev1"] and hub.store.data["items"][0]["miles"] == 4
    asked = len(hub.asked)
    hub.reply = False
    gate = hub.gate
    assert await gate.check("mcp__x__delete_event", {"eventId": "ev1"}) is None
    assert await gate.check("mcp__x__create_event", {"summary": "Easy run", "startTime": "2027-01-20", "endTime": "2027-01-21", "allDay": True}) is None
    assert len(hub.asked) == asked
    assert "said no" in await gate.check("mcp__x__delete_event", {"eventId": "ev1"})


async def test_bad_program_is_rejected_before_asking(hub, call):
    with pytest.raises(ValueError, match="Fix these"):
        await call("save_program", race="R", race_date="2099-01-01", goal="", weeks=weeks(10))
    assert not hub.asked


# --- the web

async def test_made_up_web_addresses_need_a_yes(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "HOME", tmp_path)
    asked = []
    async def no(q, d=""): asked.append(q); return False
    gate = Gate(Store(), no)
    gate.saw('{"url":"https://runner.test/plan","text":"see https://b.test/x."}')
    assert await gate.check("WebFetch", {"url": "https://runner.test/plan"}) is None
    assert await gate.check("WebFetch", {"url": "https://b.test/x"}) is None and not asked
    assert "said no" in await gate.check("WebFetch", {"url": "https://runner.test/plan?me=private"})
    for local in ("http://localhost:8765/", "http://127.0.0.1/", "http://printer.local/"):
        assert "public" in await gate.check("WebFetch", {"url": local})


# --- Mail and Messages

@pytest.fixture
def mac(monkeypatch):
    ran = []
    class Done: returncode, stdout, stderr = 0, "true", ""
    macapps._names.clear()
    monkeypatch.setattr(macapps.subprocess, "run", lambda command, **k: ran.append(command) or Done)
    return ran, Done


async def test_email_needs_connecting_then_a_yes(hub, call, mac):
    ran, _ = mac
    mail = dict(to=["pat@x.test"], subject="Hi", body="Running late")
    with pytest.raises(ValueError, match="Gmail tools instead"):
        await call("send_email", **mail)
    hub.store.data["mail"] = True
    with pytest.raises(ValueError, match="plain"):
        await call("send_email", **mail | {"to": ["pat@x.test,evil@y.test"]})
    hub.reply = False
    assert "said no" in await call("send_email", **mail) and not ran
    assert "Running late" in hub.asked[0][1]["detail"]
    hub.reply = True
    await call("send_email", **mail)
    assert ran[0][-4:] == ["pat@x.test", "Hi", "Running late", ""]


def archived(words: str) -> bytes:
    data = words.encode()
    size = bytes([len(data)]) if len(data) < 128 else b"\x81" + len(data).to_bytes(2, "little")
    return b"\x04\x0bstreamtyped\x81\xe8\x03\x84\x01NSString\x01\x94\x84\x01+" + size + data + b"\x86\x84"


async def test_texts(hub, call, mac, tmp_path, monkeypatch):
    ran, done = mac
    done.stdout = json.dumps([["Pat"], [["+1 302-555-0123", None]], [[]]])
    path = tmp_path / "chat.db"
    monkeypatch.setattr(macapps, "DATABASE", path)
    with pytest.raises(macapps.MacError, match="Full Disk Access"):
        macapps.texts()
    db = sqlite3.connect(path)
    db.executescript("""CREATE TABLE message(text, attributedBody, is_from_me, is_read, date, handle_id, associated_message_type);
        CREATE TABLE chat(guid, display_name, style); CREATE TABLE handle(id); CREATE TABLE chat_message_join(chat_id, message_id);
        INSERT INTO handle VALUES('+13025550123'); INSERT INTO chat VALUES('any;-;+13025550123','',45),('any;+;chat9','Run club',43);""")
    for n, (text, blob, mine, chat) in enumerate([("old", None, 0, 1), (None, archived("é" * 100), 0, 1), ("group hi", None, 0, 2), ("ok", None, 1, 1)]):
        db.execute("INSERT INTO message VALUES(?,?,?,0,?,1,0)", (text, blob, mine, (800000000 + n) * 10**9))
        db.execute("INSERT INTO chat_message_join VALUES(?,?)", (chat, n + 1))
    db.commit()
    assert [m["text"] for m in macapps.texts()] == ["ok", "group hi", "é" * 100, "old"]
    mine = macapps.texts(handle="(302) 555-0123")
    assert [m["text"] for m in mine] == ["ok", "é" * 100, "old"] and mine[0]["from"] == "me" and mine[1]["unread"] and mine[1]["from"] == "Pat"
    hub.store.data["texts"] = True
    await call("send_text", name="Pat", to="(302) 555-0123", words="On my way")
    assert hub.asked[-1][0] == "Send this text to Pat: On my way"
    assert ran[-1][-3:] == ["any;-;+13025550123", "On my way", "yes"]
    done.returncode, done.stderr = 1, "Not authorized to send Apple events (-1743)"
    with pytest.raises(macapps.MacError, match="Automation"):
        macapps.contacts("Pat")
