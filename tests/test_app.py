import asyncio
from datetime import date, timedelta
import json

from aiohttp import FormData
import pytest

from jarvis import config
from jarvis.app import make_app
from jarvis.hub import Hub


class FakeBrain:
    def __init__(self, hub): self.hub, self.seen, self.do = hub, [], None
    async def ask(self, text, blocks=()):
        self.seen.append((text, list(blocks)))
        return await self.do() if self.do else "Hi there."
    async def stop(self): self.stopped = True
    async def close(self): pass


@pytest.fixture
async def setup(tmp_path, monkeypatch, aiohttp_like):
    monkeypatch.setattr(config, "HOME", tmp_path / "home")
    hub = Hub()
    async def nothing(): pass
    hub.keep_fresh = nothing
    hub.brain = FakeBrain(hub)
    async with aiohttp_like(make_app(hub, voice=False)) as client:
        yield hub, client, {"Origin": f"http://127.0.0.1:{client.port}"}


@pytest.fixture
def aiohttp_like():
    from aiohttp.test_utils import TestClient, TestServer
    return lambda app: TestClient(TestServer(app))


async def until(ws, check):
    async with asyncio.timeout(5):
        while True:
            state = json.loads((await ws.receive()).data)
            if check(state):
                return state


async def test_other_websites_are_refused(setup):
    hub, client, mine = setup
    assert (await client.get("/")).status == 200
    assert (await client.get("/", headers={"Host": "evil.test"})).status == 403
    for headers in ({"Origin": "https://evil.test"}, {}):
        assert (await client.get("/ws", headers=headers)).status == 403
        assert (await client.post("/upload", headers=headers, data=b"")).status == 403


async def test_typed_request(setup):
    hub, client, mine = setup
    ws = await client.ws_connect("/ws", headers=mine)
    await ws.send_json({"type": "ask", "text": "hello"})
    s = await until(ws, lambda s: s["mode"] == "idle" and len(s["log"]) == 2)
    assert [m["text"] for m in s["log"]] == ["hello", "Hi there."]


async def test_review_keeps_only_ticked(setup):
    hub, client, mine = setup
    kept = []
    async def do(): kept.extend(await hub.review([{"title": "a"}, {"title": "b"}, {"title": "c"}])); return "ok"
    hub.brain.do = do
    ws = await client.ws_connect("/ws", headers=mine)
    await ws.send_json({"type": "ask", "text": "go"})
    s = await until(ws, lambda s: s["pending"])
    await ws.send_json({"type": "answer", "id": "stale", "value": True})
    await ws.send_json({"type": "answer", "id": s["pending"]["id"], "value": [0, 2]})
    await until(ws, lambda s: s["mode"] == "idle" and not s["pending"])
    assert [i["title"] for i in kept] == ["a", "c"]


async def test_no_answer_means_no(setup, monkeypatch):
    monkeypatch.setattr(config, "CONFIRM_TIMEOUT", 0.05)
    assert await setup[0].confirm("Delete everything?") is False


async def test_stop_declines_a_pending_change(setup):
    hub, client, mine = setup
    got = []
    async def do(): got.append(await hub.confirm("Send it?")); return ""
    hub.brain.do = do
    ws = await client.ws_connect("/ws", headers=mine)
    await ws.send_json({"type": "ask", "text": "go"})
    await until(ws, lambda s: s["pending"])
    await ws.send_json({"type": "stop"})
    await until(ws, lambda s: s["mode"] == "idle")
    assert got == [False] and hub.brain.stopped


async def test_upload(setup):
    hub, client, mine = setup
    for name, status in (("syllabus.txt", 200), ("virus.exe", 400)):
        form = FormData()
        form.add_field("file", b"Exam 1: Feb 10", filename=name)
        assert (await client.post("/upload", data=form, headers=mine)).status == status
    await asyncio.sleep(0.05)
    assert len(hub.brain.seen) == 1 and "Exam 1: Feb 10" in hub.brain.seen[0][1][0]["text"]


async def test_a_training_plan_upload(setup):
    hub, client, mine = setup
    form = FormData()
    form.add_field("file", b"Week 1: 20 miles", filename="plan.txt")
    assert (await client.post("/upload?for=plan", data=form, headers=mine)).status == 200
    await asyncio.sleep(0.05)
    assert "own_plan" in hub.brain.seen[0][0] and hub.store.data["plan_files"] == ["plan.txt"]


async def test_spoken_question_can_be_answered_on_screen(setup):
    """The voice is mid-question when the button is clicked. The click wins and the voice stops."""
    import threading
    from jarvis.audio import Cancelled
    hub = setup[0]
    class V:
        cancel = threading.Event()
        def confirm(self, q):
            self.cancel.wait(3)
            raise Cancelled
    hub.voice, hub.spoken = V(), True
    task = asyncio.create_task(hub.confirm("Add it?"))
    await asyncio.sleep(0.05)
    hub.answer(hub.pending["id"], True)
    assert await asyncio.wait_for(task, 1) is True and not hub.voice.cancel.is_set()


async def test_spoken_conversation(setup, monkeypatch):
    """Wake, ask, answer yes out loud, then a follow-up question that needs no wake word."""
    from jarvis import audio
    hub, said, heard = setup[0], [], ["add lunch", "tomorrow", ""]
    finished = asyncio.Event()
    loop = asyncio.get_running_loop()
    class V:
        import threading
        cancel, wakes = threading.Event(), 0
        def __init__(self, speech, deaf): pass
        def wait_for_wake_word(self):
            V.wakes += 1
            if V.wakes > 1:
                loop.call_soon_threadsafe(finished.set)
                raise RuntimeError("microphone unplugged")
        def listen(self): return heard.pop(0)
        def pop(self): pass
        def watch(self, done, busy):
            while not done():
                __import__("time").sleep(0.01)
            return ""
        def say(self, text): said.append(text); return ""
        def confirm(self, q): said.append(q); return True
    monkeypatch.setattr(audio, "Voice", V)
    replies = iter(["Which day?", "Done."])
    async def do():
        reply = next(replies)
        if reply == "Done.":
            assert await hub.confirm("Add Lunch?")
        return reply
    hub.brain.do = do
    await asyncio.gather(asyncio.to_thread(hub.run_voice, loop), asyncio.wait_for(finished.wait(), 5))
    assert said == ["Which day?", "Add Lunch?", "Done."] and heard == [""]
    assert hub.voice is None and "still type" in hub.voice_status  # a lost microphone doesn't end Jarvis


@pytest.mark.parametrize("cut, wakes_again", [("wake", False), ("stop", True)])
async def test_cutting_in_while_he_thinks(setup, monkeypatch, cut, wakes_again):
    """Saying "Hey Jarvis" drops the old request and hears a new one. "Stop" just goes quiet."""
    from jarvis import audio
    hub, said, heard, stopped = setup[0], [], ["long question", "short question", ""], asyncio.Event()
    finished, loop, cuts = asyncio.Event(), asyncio.get_running_loop(), [cut, "", ""]
    class V:
        import threading
        cancel, wakes = threading.Event(), 0
        def __init__(self, speech, deaf): pass
        def wait_for_wake_word(self):
            V.wakes += 1
            if V.wakes > (2 if wakes_again else 1):
                loop.call_soon_threadsafe(finished.set)
                raise RuntimeError("done")
        def listen(self): return heard.pop(0)
        def pop(self): pass
        def watch(self, done, busy):
            import time
            time.sleep(0.05)
            if c := cuts.pop(0):
                return c
            while not done():
                time.sleep(0.01)
            return ""
        def say(self, text): said.append(text); return ""
    monkeypatch.setattr(audio, "Voice", V)
    async def do():
        if len(hub.brain.seen) == 1:
            await stopped.wait()
            return "too late"
        return "Short answer."
    async def stop(): stopped.set()
    hub.brain.do, hub.brain.stop = do, stop
    await asyncio.gather(asyncio.to_thread(hub.run_voice, loop), asyncio.wait_for(finished.wait(), 5))
    assert said == ["Short answer."] and [m["text"] for m in hub.log if m["who"] == "jarvis"] == ["Short answer."]


async def test_typing_cuts_off_the_last_answer(setup):
    import threading
    hub = setup[0]
    hub.voice = type("V", (), {"cancel": threading.Event()})()
    async def do(): return "ok"
    hub.brain.do = do
    await hub.ask("quiet")
    assert not hub.voice.cancel.is_set()
    hub.mode = "speaking"
    await hub.ask("something else")
    assert hub.voice.cancel.is_set()


async def test_every_tab_opens(setup):
    from playwright.async_api import async_playwright
    hub, client, mine = setup
    start = date.today() - timedelta(days=date.today().weekday())
    program = {"race": "R", "race_date": (start + timedelta(days=13)).isoformat(), "goal": "", "goal_minutes": None, "race_miles": 26.2,
               "weeks": [{"week_of": (start + timedelta(days=7 * n)).isoformat(), "miles": 20, "long_run": 8, "focus": ""} for n in range(2)]}
    hub.store.add([{"kind": "workout", "title": "5 mi tempo", "start": date.today().isoformat(), "end": (date.today() + timedelta(days=1)).isoformat(), "miles": 5}])
    hub.store.data["program"] = program
    async with async_playwright() as p:
        browser = await p.chromium.launch(channel="chromium")
        page, errors = await browser.new_page(viewport={"width": 1280, "height": 800}), []
        page.set_default_timeout(5000)
        page.on("pageerror", lambda e: errors.append(str(e)))
        await page.goto(f"http://127.0.0.1:{client.port}/")
        weeks = [w | {"week_of": (start + timedelta(days=7 * n)).isoformat()} for n, w in enumerate(program["weeks"] * 9)]
        asking = asyncio.create_task(hub.ask_open("Right?", plan=program | {"weeks": weeks}, workouts=[], concerns=["steep"], replaces=2))
        await page.wait_for_selector("text=Save this plan")
        for tab in ("training", "school", "calendar", "messages", "web", "setup", "home"):  # a tall card must not cover the tabs
            await page.click(f"nav [data-tab={tab}]")
        await page.click("nav [data-tab=training]")
        assert "Warm-up" in await page.inner_text("#workout")
        for sub in ("program", "whoop", "runs", "fitness", "today"):
            await page.click(f"#sub [data-page={sub}]")
        await page.click("text=Save this plan")
        assert await asking is True and errors == []
        await browser.close()
