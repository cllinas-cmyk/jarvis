"""Saved logins, Strava's website, and the window that does things on the web, all against a pretend site."""
from datetime import date
import json
import time

from aiohttp import web
from aiohttp.test_utils import TestServer
import keyring
from keyring.backend import KeyringBackend
import pytest

from jarvis import browser as browser_module
from jarvis import config, logins, strava, surf
from jarvis.gate import Gate
from jarvis.hub import Hub
from jarvis.store import Store
from jarvis.tools import make_tools


class Memory(KeyringBackend):
    priority = 1

    def __init__(self): self.kept = {}
    def get_password(self, service, name): return self.kept.get((service, name))
    def set_password(self, service, name, value): self.kept[service, name] = value
    def delete_password(self, service, name): del self.kept[service, name]


def activity(n, day, miles=5.0, kind="Run"):
    local = int((date.fromisoformat(day) - date(1970, 1, 1)).total_seconds()) + 23 * 3600  # 11 PM where they ran
    return {"id": n, "name": f"Run {n}", "sport_type": kind, "start_date_local_raw": local, "start_time": "x", "distance": "9",
            "distance_raw": miles * 1609.344, "moving_time_raw": 3000, "elapsed_time_raw": 3060, "elevation_gain_raw": 10.0}


@pytest.fixture
async def site():
    """Email first, then password, then a cookie. Its log can end up signed out."""
    state = {"password": "hunter2", "tries": [], "asked": [], "models": [activity(n, "2026-12-20") for n in range(45, 0, -1)], "valid": set(), "typed": []}

    async def login(r):
        f = await r.post() if r.method == "POST" else {}
        if "password" in f:
            state["tries"].append((f["email"], f["password"]))
            if f["password"] == state["password"]:
                state["valid"].add("s1")
                reply = web.HTTPFound("/dashboard")
                reply.set_cookie("sid", "s1")
                raise reply
        if "email" in f:
            return page(f'<form method=post><input name=email value="{f["email"]}"><input type=password name=password><button>Log in</button></form>')
        return page("<form method=post><input name=email type=email><button>Next</button></form>")

    async def log(r):
        state["asked"].append(int(r.query["page"]))
        if r.cookies.get("sid") not in state["valid"] or r.headers.get("X-Requested-With") != "XMLHttpRequest":
            return web.json_response({"error": "x"}, status=401)
        at = (int(r.query["page"]) - 1) * 20
        return web.json_response({"models": state["models"][at:at + 20], "total": len(state["models"])})

    async def shop(r):
        return page("""<form action=/results><input name=q placeholder="Search shoes"><button>Go</button></form><a href=/results?q=all>All shoes</a>
          <button onclick="document.title='bought'">Buy now</button><form method=post action=/form><label>Your name <input name=who></label><button>Continue</button></form>
          <input type=password name=pw><input name=cc-number autocomplete=cc-number placeholder="Card number"><a href="javascript:document.title='js'">Script</a><p id=x></p>""")

    async def anything(r):
        state["typed"].append(dict(await r.post()) or dict(r.query))
        return page(f"<title>ok</title>Results for {r.query.get('q')}")
    page = lambda html: web.Response(text=html, content_type="text/html")
    app = web.Application()
    app.add_routes([web.route("*", "/login", login), web.get("/athlete/training_activities", log), web.get("/shop", shop), web.get("/results", anything), web.post("/form", anything)])

    async def dash(r): return page("home")
    async def away(r): raise web.HTTPFound(f"http://localhost:{r.url.port}/login")
    app.add_routes([web.get("/dashboard", dash), web.get("/away", away)])
    server = TestServer(app)
    await server.start_server()
    state["url"] = f"http://127.0.0.1:{server.port}"
    yield state
    await server.close()


@pytest.fixture
async def hub(tmp_path, monkeypatch, site):
    monkeypatch.setattr(config, "HOME", tmp_path / "home")
    monkeypatch.setattr(browser_module, "ALLOW_HTTP", True)
    monkeypatch.setattr(surf, "HEADED", False)
    monkeypatch.setattr(strava, "SITE", site["url"])
    before = keyring.get_keyring()
    keyring.set_keyring(Memory())
    h = Hub()
    h.asked, h.reply = [], True

    async def ask(question, **card):
        h.asked.append((question, card.get("detail")))
        return h.reply
    h._ask_user, h.push = ask, lambda: None
    yield h
    await h.browser.close()
    await h.surfer.close()
    keyring.set_keyring(before)


def signed_in_before(hub, site, **more):
    hub.store.data["strava_site"] = {"url": site["url"] + "/login", "hosts": ["127.0.0.1"], "saved_login": True, "read_at": 0, **more}


async def test_strava_signs_itself_back_in_and_updates(hub, site):
    logins.save("127.0.0.1", "me@x.test", "hunter2")
    signed_in_before(hub, site)
    real, strava.read_site.__defaults__ = strava.read_site.__defaults__, (0,)
    try:
        await hub.refresh_strava()
        assert site["tries"] == [("me@x.test", "hunter2")]
        assert hub.strava_summary() | {"through": ""} == {"runs": 45, "through": "", "live": True, "saved_login": True}
        assert hub.store.data["strava"]["activities"][0]["date"] == "2026-12-20"  # the day it was there, not in UTC
        assert site["asked"] == [1, 1, 2, 3]
        site["models"].insert(0, activity(99, "2026-12-28", 7))
        await hub.refresh_strava()
        assert len(site["asked"]) == 4  # too soon: left alone
        hub.store.data["strava_site"]["read_at"] = 0
        await hub.refresh_strava()
        assert site["asked"][4:] == [1] and hub.strava_summary()["runs"] == 46 and "strava" not in hub.notes
    finally:
        strava.read_site.__defaults__ = real
    everything = json.dumps(hub.snapshot()) + "".join(p.read_text(errors="ignore") for p in config.HOME.glob("*.json"))
    assert "hunter2" not in everything
    await hub.disconnect_strava()
    assert logins.get("127.0.0.1") and hub.strava_summary()["runs"] == 46 and not hub.strava_summary()["live"]


async def test_wrong_password_is_tried_once(hub, site):
    logins.save("127.0.0.1", "me@x.test", "old")
    signed_in_before(hub, site)
    for _ in range(3):
        await hub.refresh_strava()
        hub.store.data["strava_site"]["read_at"] = 0
    assert len(site["tries"]) == 1 and "Sign in again" in hub.notes["strava"]


async def test_login_is_never_typed_into_another_site(hub, site):
    assert not await hub.browser.log_in(site["url"] + "/away", ["127.0.0.1"], ("me@x.test", "hunter2"))
    assert not site["tries"]


def test_strava_merge_keeps_heart_rate():
    old = {"activities": [{"id": "1", "date": "2026-01-01", "miles": 5, "avg_hr": 150, "name": "a"}], "through": "2026-01-02"}
    out = strava.merge(old, [{"id": "1", "date": "2026-01-01", "miles": 5, "avg_hr": None, "name": "b"}], "2026-01-01")
    assert out["activities"][0]["avg_hr"] == 150 and out["activities"][0]["name"] == "b" and out["through"] == "2026-01-02"


@pytest.fixture
def do(hub, site):
    tools = {t.name: t for t in make_tools(hub)}

    async def run(tool_name, **args):
        out = (await tools[tool_name].handler(args))["content"]
        return out[0]["text"]

    async def local(url):  # the pretend site is on this computer, which the real rule refuses
        return None if "127.0.0.1" in url else await Gate.address(hub.gate, url)
    hub.gate.address = local
    run.n = lambda text: next(n for n, c in hub.surfer.controls.items() if c["text"].startswith(text))
    return run


async def test_searching_what_you_said_needs_no_yes(hub, site, do):
    hub.said = ["Find me some trail shoes, size nine"]
    await do("web_open", url=site["url"] + "/shop")
    assert "Results for trail shoes" in await do("web_type", n=do.n("Search"), text="trail shoes", enter=True)
    assert not hub.asked and hub.surfing["title"] == "ok"
    await do("web_look", move="back")
    hub.reply = False
    assert "said no" in await do("web_type", n=do.n("Search"), text="their home address", enter=True)
    assert hub.asked[-1][1] == "their home address" and len(site["typed"]) == 1


async def test_forms_ask_and_secrets_and_money_are_refused(hub, site, do):
    hub.said = ["fill in my name"]
    await do("web_open", url=site["url"] + "/shop")
    for field in ("pw", "Card number"):
        with pytest.raises(ValueError, match="for the user to type"):
            await do("web_type", n=do.n(field), text="name")
    with pytest.raises(ValueError, match="card numbers"):
        await do("web_type", n=do.n("Your name"), text="4242 4242 4242 4242")
    with pytest.raises(ValueError, match="for the user"):
        await do("web_click", n=do.n("Buy now"))
    with pytest.raises(ValueError, match="doesn't open"):
        await do("web_click", n=do.n("Script"))
    assert await hub.surfer.page.title() == "" and not hub.asked
    await do("web_type", n=do.n("Your name"), text="Sam")
    await do("web_click", n=do.n("Continue"))
    assert [q.split(" on ")[0] for q, _ in hub.asked] == ["Put this in Your name", "Click Continue"] and site["typed"] == [{"who": "Sam"}]
    with pytest.raises(ValueError, match="any more"):
        await do("web_click", n=140)


async def test_web_window_cant_reach_your_sign_ins(hub, site, do):
    await hub.browser.log_in(site["url"] + "/login", ["127.0.0.1"], ("me@x.test", "hunter2"))
    assert await hub.browser.json(site["url"] + "/athlete/training_activities?page=1", **{"X-Requested-With": "XMLHttpRequest"})
    await do("web_open", url=site["url"] + "/shop")
    assert not [c for c in await hub.surfer.context.cookies() if c["name"] == "sid"]


async def test_addresses(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "HOME", tmp_path)
    asked = []
    async def no(q, d=""): asked.append(d); return False
    gate = Gate(Store(), no)
    assert await gate.address("https://www.youtube.com") is None and not asked
    for made_up in ("https://my-secret.evil.test/", "https://evil.test/?d=secret", "https://evil.test/secret"):
        assert "said no" in await gate.address(made_up)
    for never in ("file:///etc/passwd", "javascript:alert(1)", "http://127.0.0.1:8765/", "http://localhost/"):
        assert "public" in await gate.address(never)


async def test_play_a_video(hub, monkeypatch):
    video = lambda n: {"videoRenderer": {"videoId": n, "title": {"runs": [{"text": "Shin "}, {"text": "rolling"}]}, "ownerText": {"runs": [{"text": "Coach"}]}, "lengthText": {"simpleText": "2:49"}}}
    class Page:
        text = "x ytInitialData = " + json.dumps({"a": [{"b": video("WvYqZR-ufa4")}, video("bad id")]}) + ";</script>"
        def raise_for_status(self): pass
    monkeypatch.setattr(surf.requests, "get", lambda *a, **k: Page())
    opened = []
    hub.open_url = opened.append
    tools = {t.name: t for t in make_tools(hub)}
    found = json.loads((await tools["find_videos"].handler({"words": "shins"}))["content"][0]["text"])["found"]
    assert [(v["title"], v["channel"], v["url"]) for v in found] == [("Shin rolling", "Coach", "https://www.youtube.com/watch?v=WvYqZR-ufa4")]
    await tools["open_for_user"].handler({"url": found[0]["url"]})
    assert opened == [found[0]["url"]] and not hub.asked


def test_reads_the_layout_strava_uses():
    [run] = strava.from_page({"models": [activity(5, "2026-09-18", 6.22)]})
    assert run == {"id": "5", "date": "2026-09-18", "type": "run", "name": "Run 5", "miles": 6.22, "minutes": 50.0, "elapsed": 51.0, "avg_hr": None, "climb_ft": 33}
