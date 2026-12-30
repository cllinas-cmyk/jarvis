"""Connects the screen, the voice, Claude and what's stored. Everything the screen shows comes from here."""
import asyncio
from datetime import date, datetime, timedelta
import json
import re
import subprocess
import threading
import time
import uuid

from . import canvas, canvas_site, coach, config, files, garmin, logins, macapps, month, strava, training, updates, whoop
from .brain import PROBLEMS, Brain, JarvisError, read_calendar, read_gmail
from .browser import Browser, BrowserError, SignedOut, clean_address, host_of
from .gate import Gate
from .speech import SAMPLE, Speech
from .notebook import TEMPLATES, WELCOME, Notebook, belongs, to_doc
from .store import Store
from .surf import Surfer


REVIEW = "Give me my weekly training review."
DOING = {"coach_report": "Going over your training", "past_runs": "Looking back at your old runs", "save_program": "Writing your plan",
         "propose_items": "Laying out your workouts", "adjust_workouts": "Changing your plan", "get_dashboard": "Checking your week",
         "list_events": "Checking your calendar", "create_event": "Updating your calendar", "delete_event": "Updating your calendar",
         "search_threads": "Checking your email", "WebSearch": "Searching the web", "WebFetch": "Reading a page", "web_open": "Opening a website",
         "read_file": "Reading your file", "read_page": "Reading your notes", "search_pages": "Looking through your notes",
         "write_page": "Writing a page", "add_to_page": "Adding to your page", "rewrite_page": "Rewriting your page"}
COACHING = ("[They're typing to you as their coach in the Training tab. This isn't read aloud, so write like a real coach messaging their "
            "runner: up to about 120 words in short paragraphs, plain text, no markdown. If you need something from them, use ask_athlete "
            "so they can tap an answer. Put changes through adjust_workouts, propose_items or save_program, don't just describe them.]\n")


class Hub:
    def __init__(self, store: Store | None = None, extra_servers: dict | None = None):
        self.store = store or Store()
        self.gate = Gate(self.store, self.confirm)
        self.notebook = Notebook()
        self.extra_servers = extra_servers
        self.brain = Brain(self, extra_servers)
        self.speech = Speech(self._speech_changed)
        self.sockets: set = set()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.log: list[dict] = []
        self.mode = "idle"             # idle, listening, thinking, speaking
        self.voice = None
        self.voice_status = "loading"  # loading, on, muted, or a problem in words
        self.calendar_status = self.gmail_status = "checking"  # then "connected" or one of PROBLEMS
        self.canvas_error = ""
        self.garmin_error = ""
        self.pending: dict | None = None
        self.panel: dict | None = None
        self.stopping = False
        self.activity = ""               # what Claude is doing right now, in plain words
        self.looking = False             # the coach is going over your training
        self.spoken = False            # was the current request made out loud?
        self.lock = asyncio.Lock()
        self.queued: list[str] = []
        self.garmin_read = 0.0
        self.whoop_read = 0.0
        self.browser = Browser()
        self.surfer = Surfer()
        self.surfing: dict | None = None   # the page open in the web window
        self.videos: dict | None = None    # the last YouTube search
        self.said: list[str] = []          # your last few requests
        self.updated: dict[str, float] = {}  # when each connection was last read
        self.site_links: set[str] = set()  # links Jarvis has seen on your sites, so it may follow them
        self.notes: dict[str, str] = {}    # what to say next to each connection when something's up
        self.inbox: dict | None = None        # from the Mac's Mail app
        self.gmail: list[dict] | None = None  # from the Gmails connected to Claude
        self.update = ""                      # a newer version that's ready
        self.texts: list[dict] = []
        self.tasks: set = set()

    # --- the screen ---

    def snapshot(self) -> dict:
        pending = {k: v for k, v in self.pending.items() if k != "future"} if self.pending else None
        return {"mode": self.mode, "voice": self.voice_status, "speech": self.speech.snapshot(), "log": self.log[-30:], "pending": pending,
                "activity": self.activity, "looking": self.looking, "pace": self.store.data["pace"], "calendar_off": self.store.data["calendar_off"], "athlete": self.store.data["athlete"],
                "suggestion": self.store.data["suggestion"], "panel": self.panel, "google": {app: {"connected": status in ("connected", "unread"), "checking": status == "checking", "problem": PROBLEMS.get(status, "")}
                                                  for app, status in (("calendar", self.calendar_status), ("mail", self.gmail_status))}, "files": [n for n in files.names() if n not in self.store.data["plan_files"]],
                "plan_files": [n for n in files.names() if n in self.store.data["plan_files"]],
                "canvas": {"connected": bool(self.store.data["canvas_url"]), "error": self.canvas_error},
                "garmin": {"connected": garmin.connected(), "error": self.garmin_error}, "whoop": whoop.connected(), "whoop_waiting": whoop.waiting(),
                "strava": self.strava_summary(), "surfing": self.surfing, "videos": self.videos, "updated": self.updated,
                "training": {"runs": [coach.brief(r) for r in coach.runs(self.store.data)[-12:]][::-1],
                             "days": (self.store.data["whoop"] or {}).get("days", [])[::-1],
                             "activities": (self.store.data["whoop"] or {}).get("activities", [])[:12],
                             "load": coach.load(self.store.data, date.today()),
                             "felt": self.store.data["checkins"][-6:][::-1]},
                "canvas_site": self.store.data["canvas_site"], "canvas_address": config.CANVAS_ADDRESS,
                "mail": self.store.data["mail"] or self.gmail_status in ("connected", "unread") or self.gmail is not None, "texts": self.store.data["texts"], "notes": self.notes,
                "sites": [{k: s.get(k) for k in ("name", "url", "work", "saved_login")} for s in self.store.data["sites"]],
                "inbox": self.all_mail(), "version": updates.current(), "update": self.update, "recent_texts": self.texts[:30], "setup_hidden": self.store.data["setup_hidden"],
                "hidden": self.store.data["hidden"], "notices": (dashboard := self.store.dashboard(days=21)) and self.notices(dashboard), "dashboard": dashboard,
                "pages": self.notebook.index(), "school": self.school(), "templates": [[n, icon] for n, (icon, _) in TEMPLATES.items()],
                "month": month.days(self.store, date.today(), dashboard["coach"])}

    def school(self) -> dict:
        """Everything for the School tab, with each date matched to its class page."""
        school, classes = self.store.school(date.today()), self.notebook.classes()
        for item in [*school["todo"], *school["finished"], *school["exams"]]:
            item["class"] = next((p["id"] for p in classes if belongs(item, p)), "")
        have = files.names()
        school["files"] = {p["id"]: [f for f in have if belongs({"title": f, "course": ""}, p)] for p in classes}
        gone = set(self.store.data["gone"])
        school["hidden"] = [{"id": i["id"], "title": i["title"], "start": i["start"]} for i in [*self.store.data["canvas"], *self.store.data["calendar"]] if i["id"] in gone][:60]
        return school

    def sort_classes(self, courses: list[str] = ()) -> None:
        """Give every class Canvas knows about a page of its own, once."""
        today = date.today().isoformat()
        current = [*courses, *(i["course"] for i in self.store.data["canvas"] if i["start"] >= today)]
        if new := self.notebook.add_courses(current, self.store.data["courses_seen"]):
            self.store.data["courses_seen"] += new
            self.store.save()

    def welcome(self) -> None:
        if not self.store.data["welcomed"]:
            if not self.notebook.pages:
                self.notebook.create("Getting started", icon="👋", doc=to_doc(WELCOME))
            self.store.data["welcomed"] = True
            self.store.save()

    def tell(self, message: dict, but=None) -> None:
        """Send something small to every open window, other than the one it came from."""
        for socket in list(self.sockets):
            if socket is not but:
                self.start(socket.send_str(json.dumps(message)))

    def page_changed(self, page_id: str, added: list | None = None, but=None) -> None:
        self.tell({"now": "changed", "id": page_id, "version": self.notebook.get(page_id)["version"]} | ({"added": added} if added else {}), but)
        self.push()

    def notices(self, dashboard: dict) -> list[dict]:
        """Things worth acting on, each with a button that asks Jarvis to do it."""
        out = []
        if waiting := self.new_syllabi():
            out.append({"text": f"I found {len(waiting)} {'syllabus' if len(waiting) == 1 else 'syllabi'} in Canvas: "
                                f"{', '.join(n.split(' syllabus')[0] for n in waiting)}.", "label": "Add the exam dates",
                        "ask": "Go through my new syllabi one at a time with next_syllabus until none are left. For each, "
                               "propose every dated exam, quiz and assignment."})
        if flags := dashboard["coach"]["flags"]:
            out.append({"text": " ".join(flags), "label": "Adjust my plan",
                        "ask": "Look at my coach report and suggest changes to my plan, with the reason."})
        if ran := dashboard["coach"].get("ask_about"):
            pace = f" at {ran['pace']} a mile" if ran.get("pace") else ""
            when = "today" if ran["date"] == date.today().isoformat() else "yesterday" if ran["date"] == (
                date.today() - timedelta(days=1)).isoformat() else "two days ago"
            out.append({"text": f"You ran {ran['miles']:.1f} miles{pace} {when}. How did it feel?", "label": "Tell my coach",
                        "ask": "I want to tell you how my last run felt."})
        if dashboard["program"] and self.store.data["reviewed"] != self._week() and date.today().weekday() in (6, 0) \
                and dashboard["coach"]["days_to_race"] >= 0:
            out.append({"text": "Your training week is done. Let's look at how it went.", "label": "Review my week", "ask": REVIEW})
        for n in out:  # numbers change daily, so they don't bring a hidden card back
            n["id"] = re.sub(r"[\d.]+", "#", n["text"]) if n["label"] == "Adjust my plan" else n["text"]
        return [n for n in out if n["id"] not in self.store.data["hidden"]]

    def hide(self, card: str) -> None:
        """Ignore a card on Home or in Training. It only comes back if it has something new to say."""
        if card == "suggestion":
            self.store.data["suggestion"] = None
        else:
            self.store.data["hidden"] = [*self.store.data["hidden"], card[:600]][-60:]
        self.store.save()
        self.push()

    @staticmethod
    def _week() -> str:
        """The Monday of the week being reviewed: this week on a Sunday, last week on a Monday."""
        ended = date.today() - timedelta(days=1)
        return (ended - timedelta(days=ended.weekday())).isoformat() if date.today().weekday() == 0 else (
            date.today() - timedelta(days=date.today().weekday())).isoformat()

    def strava_summary(self) -> dict | None:
        saved, site = self.store.data["strava"], self.store.data["strava_site"]
        if not saved and not site:
            return None
        return {"runs": sum("run" in a["type"] for a in (saved or {}).get("activities", [])), "through": (saved or {}).get("through", ""),
                "live": bool(site), "saved_login": bool((site or {}).get("saved_login"))}

    def all_mail(self) -> dict | None:
        """Gmail and the Mail app together. The same email in both is shown once."""
        mac = self.inbox if self.store.data["mail"] else None
        if self.gmail is None:
            return mac
        key = lambda m: (m["subject"], m["date"][:13])
        have = {key(m) for m in self.gmail}
        extra = [m for m in (mac or {}).get("messages", []) if key(m) not in have]
        messages = sorted([*self.gmail, *extra], key=lambda m: m["date"], reverse=True)
        return {"messages": messages, "unread": sum(m["unread"] for m in messages), "addresses": sorted({m["account"] for m in messages})}

    def open_url(self, url: str) -> None:
        """Show a page in your own browser."""
        subprocess.run(["open", url], check=True, timeout=15)

    def new_syllabi(self) -> list[str]:
        have = files.names()
        return [n for n in self.store.data["syllabi"].values()
                if n and n in have and n not in self.store.data["syllabi_seen"]]

    def push(self) -> None:
        message = json.dumps(self.snapshot())
        for socket in list(self.sockets):
            self.start(socket.send_str(message))

    def start(self, work) -> None:
        async def guarded():
            try:
                await work
            except ConnectionError:
                pass  # a browser tab closed
        task = asyncio.get_running_loop().create_task(guarded())
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    def set_mode(self, mode: str) -> None:
        self.mode = mode
        self.push()

    def doing(self, action: str) -> None:
        self.activity = DOING.get(action, self.activity)
        self.push()

    def show(self, title: str, text: str) -> None:
        self.panel = {"title": title, "text": text}
        self.push()

    def say_on_screen(self, who: str, text: str) -> None:
        self.log.append({"who": who, "text": text})
        self.push()

    # --- asking you ---

    async def ask_open(self, question: str, **card):
        """A question the user can tap or type an answer to. Gives True, their words, or False."""
        self.say_on_screen("jarvis", question)
        answer = await self._ask_user(question, wait=1800, open=True, **card)
        if isinstance(answer, list):
            answer = ", ".join(str(a) for a in answer)[:500]
        if answer:
            said = "Looks good, save it." if answer is True else str(answer)
            self.gate.saw(said)
            self.said = [*self.said[-4:], said]
            self.say_on_screen("you", said)
        return answer

    async def _ask_user(self, question: str, wait: float = 0, **card):
        future = asyncio.get_running_loop().create_future()
        self.pending = {"id": uuid.uuid4().hex, "question": question, "future": future, **card}
        previous, self.mode = self.mode, "listening" if self.spoken else self.mode
        self.push()
        listener = None
        if self.spoken and self.voice:
            def finish(answer):
                if not future.done():
                    future.set_result(answer)

            def by_voice():
                try:
                    answer = self.voice.confirm(question)
                except Exception:  # cancelled by a click, or the microphone failed: the buttons still work
                    return
                loop.call_soon_threadsafe(finish, answer)
            loop = asyncio.get_running_loop()
            listener = loop.run_in_executor(None, by_voice)
        try:
            return await asyncio.wait_for(future, wait or config.CONFIRM_TIMEOUT)
        except TimeoutError:
            return False
        finally:
            if listener:
                self.voice.cancel.set()  # in case the answer came from the screen
                await listener
                self.voice.cancel.clear()
            self.pending = None
            self.set_mode(previous)

    async def confirm(self, question: str, detail: str = "") -> bool:
        return bool(await self._ask_user(question, detail=detail))

    async def review(self, items: list[dict]) -> list[dict]:
        """Show a checklist. A spoken yes keeps everything; on screen you can untick some."""
        thing = "date" if len(items) == 1 else "dates"
        answer = await self._ask_user(f"I found {len(items)} {thing}. They're on screen. Should I save them all?",
                                      items=items)
        if answer is True:
            return items
        return [items[i] for i in answer if 0 <= i < len(items)] if isinstance(answer, list) else []

    def answer(self, pending_id: str, value) -> None:
        if self.pending and self.pending["id"] == pending_id and not self.pending["future"].done():
            self.pending["future"].set_result(value)

    # --- talking to Claude ---

    def reopen(self, name: str) -> None:
        if name not in files.names():
            raise ValueError(f"No file called {name}")
        self.queued.append(name)

    async def ask(self, text: str, spoken: bool = False, file: str = "", shown: str = "", coaching: bool = False,
                  doing: str = "", page: str = "") -> str:
        if self.pending and self.pending.get("open") and not spoken and not file:
            self.answer(self.pending["id"], shown or text)  # typing answers the question that's up
            return ""
        if not spoken and self.voice and self.mode == "speaking":
            self.voice.cancel.set()  # typing something new cuts off the last answer
        looking_at = self.notebook.pages.get(page)
        where = f"[They have their page \"{looking_at['title'] or 'Untitled'}\" open, id {page}. \"This page\" or \"my notes\" means that one. Read it with read_page.]\n" if looking_at else ""
        async with self.lock:
            self.spoken, self.stopping, self.activity = spoken, False, doing
            self.gate.saw(text)
            self.said = [*self.said[-4:], text]
            if text == REVIEW:
                self.store.data["reviewed"] = self._week()
                self.store.save()
            self.say_on_screen("you", shown or text)
            self.set_mode("thinking")
            try:
                reply = await self.brain.ask((COACHING if coaching else "") + where + text, files.blocks(file) if file else [])
                while self.queued and not self.stopping:
                    name = self.queued.pop(0)
                    reply = await self.brain.ask(f"Here is {name}. Carry on with what I asked.", files.blocks(name))
            except (JarvisError, ValueError) as e:
                reply = str(e)
            finally:
                self.queued.clear()
                self.spoken, self.activity = False, ""
                self.set_mode("idle")
            if self.stopping:
                return ""
            if reply:
                self.say_on_screen("jarvis", reply)
            return reply

    async def interrupt(self) -> None:
        """Drop whatever Claude is working on."""
        if self.lock.locked():
            self.stopping = True
            await self.brain.stop()

    async def stop(self) -> None:
        """The Stop button: quit talking, drop any question, and interrupt Claude."""
        if self.voice:
            self.voice.cancel.set()
        if self.pending:
            self.answer(self.pending["id"], False)
        await self.interrupt()

    # --- voice, on its own thread ---

    def run_voice(self, loop: asyncio.AbstractEventLoop) -> None:
        from .audio import Cancelled, Voice

        def on_loop(fn, *args):
            loop.call_soon_threadsafe(fn, *args)

        def wait_for(work):
            return asyncio.run_coroutine_threadsafe(work, loop)

        def rest():  # unless something typed is already being worked on
            if not self.lock.locked():
                self.set_mode("idle")

        def status(text):
            self.voice_status = text
            on_loop(self.push)
        try:
            silent = ("My microphone is silent. Turn on Jarvis in System Settings, Privacy and Security, Microphone, "
                      "then quit and reopen me. You can still type.")
            self.voice = Voice(self.speech, deaf=lambda quiet: status(silent if quiet else "on"))
            status("on")
            while True:
                try:
                    self.voice.wait_for_wake_word()
                    more = True
                    while more:
                        on_loop(self.set_mode, "listening")
                        text = self.voice.listen()
                        on_loop(self.set_mode, "idle")
                        if not text:
                            break
                        if not self.pending:
                            wait_for(self.interrupt()).result()  # a new request replaces the old one
                        asking = wait_for(self.ask(text, spoken=True))
                        if cut_in := self.voice.watch(asking.done, lambda: self.pending is not None):
                            wait_for(self.interrupt()).result()
                            asking.result()
                        elif reply := asking.result():
                            on_loop(self.set_mode, "speaking")
                            cut_in = self.voice.say(reply)
                        else:
                            break
                        more = cut_in == "wake" or not cut_in and reply.endswith("?")  # after a question, keep listening
                        if cut_in == "wake":
                            self.voice.pop()
                except Cancelled:
                    pass
                on_loop(rest)
        except Exception as e:  # typing still works without a microphone
            print(f"[voice] {type(e).__name__}: {e}")
            self.voice = None
            status("Voice isn't working. Check microphone access, then reopen Jarvis. You can still type.")

    def set_muted(self, muted: bool) -> None:
        if self.voice:
            (self.voice.muted.set if muted else self.voice.muted.clear)()
            self.voice_status = "muted" if muted else "on"
            self.push()

    # --- the coach ---

    async def build_plan(self, raw: dict) -> None:
        """The plan builder's answers, handed to the coach."""
        try:
            answers = training.clean_answers(raw)
        except (ValueError, TypeError, KeyError) as e:
            self.say_on_screen("jarvis", str(e) if isinstance(e, ValueError) and "isoformat" not in str(e) else "Something in those answers didn't make sense. Try again.")
            return
        self.store.data["athlete"] = answers
        self.store.save()
        said = training.builder_text(answers)
        await self.ask("Build my training plan. These are my answers from the plan builder:\n" + said, shown="Build my plan.\n" + said, coaching=True)

    async def use_plan(self, name: str) -> None:
        """A plan they already have, from a file."""
        if name not in files.names():
            return
        self.store.data["plan_files"] = [*[n for n in self.store.data["plan_files"] if n != name], name][-20:]
        self.store.save()
        await self.stop()  # their own plan beats whatever was being asked
        await self.ask(training.OWN_PLAN.format(name=name), file=name, shown=f"Here's my training plan: {name}", coaching=True, doing="Reading your plan")

    async def check_in(self, day: str, effort: int, pain: str) -> None:
        training.save_checkin(self.store, day, effort, pain)
        self.push()
        await training.look(self)

    # --- keeping up to date ---

    def saw_events(self, events: list[dict]) -> None:
        known = {e["id"]: e for e in self.store.data["calendar"]}
        known.update((e["id"], e) for e in events)
        self.store.data["calendar"] = list(known.values())
        self.store.save()
        self.push()

    def forget_event(self, event_id: str | None) -> None:
        self.store.data["calendar"] = [e for e in self.store.data["calendar"] if e["id"] != event_id]
        self.store.save()
        self.push()

    async def refresh_canvas(self) -> None:
        if self.store.data["canvas_site"]:
            await self.read_canvas_site()
            return
        if not self.store.data["canvas_url"]:
            return
        try:
            self.store.data["canvas"] = await canvas.fetch(self.store.data["canvas_url"])
            self.canvas_error = ""
            self.store.save()
            self.sort_classes()
        except ValueError as e:
            self.canvas_error = str(e)
        except Exception as e:
            print(f"[canvas] {type(e).__name__}")  # the error text could contain the private link
            self.canvas_error = "Couldn't reach Canvas. Showing the last copy."
        self.push()

    async def set_canvas(self, url: str) -> None:
        try:
            self.store.data["canvas_url"] = canvas.check_url(url)
        except ValueError as e:
            self.canvas_error = str(e)
            self.push()
            return
        await self.refresh_canvas()

    async def read_canvas_site(self) -> None:
        base, data = self.store.data["canvas_site"], self.store.data
        try:
            if not await canvas_site.signed_in(self.browser, base):
                raise BrowserError("Canvas signed you out. Click Sign in again.")
            found, courses = [], await canvas_site.courses(self.browser, base)
            for course in courses:
                found += await canvas_site.assignments(self.browser, base, course)
            data["canvas"], self.canvas_error = found, ""
            self.updated["canvas"] = time.time()
            self.store.save()
            self.sort_classes([c["code"] for c in courses])
            self.push()
            for course in courses:
                if not data["syllabi"].get(str(course["id"])):
                    data["syllabi"][str(course["id"])] = await canvas_site.syllabus(self.browser, base, course) or ""
                    self.store.save()
        except BrowserError as e:
            self.canvas_error = str(e)
        except Exception as e:
            print(f"[canvas] {type(e).__name__}: {e}")
            self.canvas_error = "Couldn't read Canvas just now. Showing the last copy."
        self.push()

    # --- connecting things ---

    async def _connecting(self, name: str, work) -> bool:
        """Run a connection step and show how it's going next to that connection."""
        self.notes[name] = "Working on it"
        self.push()
        try:
            await work
            self.notes.pop(name, None)
            return True
        except ValueError as e:  # these are written for the user
            self.notes[name] = str(e)
        except Exception as e:
            print(f"[{name}] {type(e).__name__}")
            self.notes[name] = "That didn't work. Try again in a minute."
        finally:
            self.push()
        return False

    async def connect_canvas_site(self, address: str) -> None:
        async def work():
            url = clean_address(address)
            base = f"{url.split('://')[0]}://{url.split('://')[1].split('/')[0]}"
            await self.browser.sign_in(base)
            if not await canvas_site.signed_in(self.browser, base):
                raise ValueError("I couldn't get into Canvas. Sign in all the way until you see your courses, then close the window.")
            self.store.data["canvas_site"] = base
            self.store.save()
        if await self._connecting("canvas_site", work()):
            await self.refresh_canvas()

    async def _login(self, host: str, user: str, password: str) -> tuple[str, str] | None:
        """Save a login if one was given, and return whichever is saved."""
        if user.strip() and password:
            await asyncio.to_thread(logins.save, host, user.strip(), password)
        return await asyncio.to_thread(logins.get, host)

    async def read_site(self, site: dict, url: str) -> dict:
        """Look at a page on one of your sites, signing back in with your saved login if it signed you out."""
        try:
            return await self.browser.read(url, site["hosts"])
        except SignedOut:
            if not site.get("saved_login") or site.get("stuck") or not await self._sign_back_in(site):
                raise
        return await self.browser.read(url, site["hosts"])

    async def _sign_back_in(self, site: dict) -> bool:
        login = await asyncio.to_thread(logins.get, host_of(site["url"]))
        ok = bool(login) and await self.browser.log_in(site["url"], site["hosts"], login)
        site["stuck"] = not ok  # try once, then wait for you, so nobody's account gets locked
        self.store.save()
        return ok

    async def connect_strava_site(self, user: str = "", password: str = "") -> None:
        """You've read that Strava doesn't allow this and turned it on anyway."""
        async def work():
            login = await self._login("strava.com", user, password)
            await self.browser.sign_in(strava.SITE + "/login", login=login, done=r"https://www\.strava\.com/(dashboard|athlete)")
            found = await strava.read_site(self.browser, self.store.data["strava"])
            if found is None:
                raise ValueError("I couldn't get into Strava. Sign in until you see your home page.")
            self.store.data["strava"] = found
            self.store.data["strava_site"] = {"url": strava.SITE + "/login", "hosts": ["strava.com"], "saved_login": bool(login), "read_at": time.time()}
            self.updated["strava"] = time.time()
            coach.mark_done(self.store.data)
            self.store.save()
        await self._connecting("strava", work())

    async def refresh_strava(self, force: bool = False) -> None:
        site = self.store.data["strava_site"]
        if not site or time.time() - site["read_at"] < (600 if force else config.STRAVA_SECONDS):
            return
        site["read_at"] = time.time()  # even if it fails, so it never hammers the site
        try:
            found = await strava.read_site(self.browser, self.store.data["strava"])
            if found is None and site["saved_login"] and not site.get("stuck") and await self._sign_back_in(site):
                found = await strava.read_site(self.browser, self.store.data["strava"])
            if found is None:
                self.notes["strava"] = "Strava signed you out. Click Sign in again."
            else:
                self.store.data["strava"] = found
                self.updated["strava"] = time.time()
                self.notes.pop("strava", None)
        except BrowserError as e:
            self.notes["strava"] = str(e)
        except Exception as e:
            print(f"[strava] {type(e).__name__}")
            self.notes["strava"] = "Couldn't read Strava just now. I'll try again later."

    async def disconnect_strava(self) -> None:
        """Stop looking at the website and forget the login. Your history stays."""
        async def work():
            self.store.data["strava_site"] = None
            self.store.save()
            await asyncio.to_thread(logins.forget, "strava.com")
        await self._connecting("strava", work())

    async def connect_site(self, name: str, address: str, is_work: bool, user: str = "", password: str = "") -> None:
        async def work():
            url, label = clean_address(address), name.strip()[:40]
            if not label:
                raise ValueError("Give it a name, like Work schedule.")
            login = await self._login(host_of(url), user, password)
            end = await self.browser.sign_in(url, login=login)
            if login and host_of(end) != host_of(url):  # the page with your shifts is on another address
                await asyncio.to_thread(logins.save, host_of(end), *login)
            sites = [s for s in self.store.data["sites"] if s["name"].casefold() != label.casefold()]
            self.store.data["sites"] = sites + [{"name": label, "url": end, "hosts": sorted({host_of(url), host_of(end)}), "work": is_work, "saved_login": bool(login)}]
            self.store.save()
        await self._connecting("sites", work())

    def remove_site(self, name: str) -> None:
        for s in self.store.data["sites"]:
            if s["name"] == name and s.get("saved_login"):
                for host in s["hosts"]:
                    self.start(asyncio.to_thread(logins.forget, host))
        self.store.data["sites"] = [s for s in self.store.data["sites"] if s["name"] != name]
        self.store.save()
        self.push()

    async def connect_whoop(self, client_id: str, secret: str) -> None:
        async def work():
            if not client_id.strip() or not secret.strip():
                raise ValueError("I need both the Client ID and the Client Secret.")
            await asyncio.to_thread(self.open_url, whoop.begin(client_id, secret))
        await self._connecting("whoop", work())

    async def finish_whoop(self, address: str) -> None:
        async def work():
            await asyncio.to_thread(whoop.finish, address)
        if await self._connecting("whoop", work()):
            await self.refresh_training(force=True)

    async def connect_strava(self, path=None) -> None:
        """From the newest archive in Downloads, or a file dropped on the window."""
        async def work():
            copy = await asyncio.to_thread(strava.load, path) if path else await asyncio.to_thread(strava.find)
            self.store.data["strava"] = strava.merge(self.store.data["strava"], copy["activities"], copy["through"])
            self.updated["strava"] = time.time()
            coach.mark_done(self.store.data)
            self.store.save()
        await self._connecting("strava", work())

    async def connect_app(self, name: str) -> None:
        async def work():
            if name == "mail":
                self.inbox = await asyncio.to_thread(macapps.mail_list, 20)
            else:
                self.texts = await asyncio.to_thread(macapps.texts, 30)
            self.store.data[name] = True
            self.updated[name] = time.time()
            self.store.save()
        await self._connecting(name, work())

    async def refresh_messages(self, *names: str) -> None:
        """Re-read texts and the Mail app quietly. The screen only changes if something did."""
        for name in names or ("mail", "texts"):
            if not self.store.data[name]:
                continue
            before = (self.inbox, self.texts)
            try:
                if name == "mail":
                    self.inbox = await asyncio.to_thread(macapps.mail_list, 20)
                else:
                    self.texts = await asyncio.to_thread(macapps.texts, 30)
                self.updated[name] = time.time()
                was_broken = self.notes.pop(name, None)
            except ValueError as e:  # written for the user
                was_broken = self.notes.get(name) != str(e)
                self.notes[name] = str(e)
            except Exception as e:
                print(f"[{name}] {type(e).__name__}")
                continue
            if was_broken or before != (self.inbox, self.texts):
                self.push()

    async def refresh_training(self, force: bool = False) -> None:
        await self.refresh_garmin(force)
        await self.refresh_strava(force)
        if whoop.connected() and (force or not self.whoop_read or time.monotonic() - self.whoop_read > 900):
            self.whoop_read = time.monotonic()
            try:
                self.store.data["whoop"] = await asyncio.to_thread(whoop.read)
                self.updated["whoop"] = time.time()
                self.notes.pop("whoop", None)
            except Exception as e:
                print(f"[whoop] {type(e).__name__}")
                self.notes["whoop"] = "Couldn't read WHOOP. If this keeps happening, connect it again."
        coach.mark_done(self.store.data)
        self.store.save()
        self.push()

    def _status(self, app: str, status: str) -> str:
        """One failed look soon after a good one is a hiccup, not a lost connection."""
        return "connected" if status in ("failed", "missing", "unread") and time.time() - self.updated.get(app, 0) < 5400 else status

    async def refresh_calendar(self) -> None:
        status, events = await read_calendar(self.extra_servers, self.store.data["calendar"])
        self.calendar_status = self._status("calendar", status)
        if events is not None:
            self.updated["calendar"] = time.time()
            self.store.data["calendar"] = events
            self.store.save()
        self.push()

    async def refresh_gmail(self) -> None:
        status, found = await read_gmail(self.extra_servers)
        self.gmail_status = self._status("mail", status)
        if found is not None:  # a hiccup keeps the last good copy
            self.gmail = found
            self.updated["mail"] = time.time()
        self.push()

    def show_calendar(self, name: str, on: bool) -> None:
        """Which calendars the Calendar tab shows. Only changes the view."""
        off = [n for n in self.store.data["calendar_off"] if n != name]
        self.store.data["calendar_off"] = off if on else [*off, name[:80]]
        self.store.save()
        self.push()

    def set_pace(self, minutes: int) -> None:
        if minutes in config.PACES:
            self.store.data["pace"] = minutes
            self.store.save()
            self.push()

    # --- updating Jarvis itself ---

    async def check_updates(self) -> None:
        failed = config.HOME / "update-failed"
        if failed.exists():
            failed.unlink()
            self.notes["updates"] = "The last update didn't work, so I put the old version back."
        try:
            self.update = await asyncio.to_thread(updates.newer)
            self.updated["updates"] = time.time()
        except Exception as e:
            print(f"[updates] {type(e).__name__}")
        self.push()

    async def install_update(self) -> None:
        async def work():
            if not self.update:
                raise ValueError("You already have the newest version.")
            await asyncio.to_thread(updates.install)
        if await self._connecting("updates", work()):
            self.notes["updates"] = "Updating. I'll close and come back in a minute or two."
            self.push()
            await asyncio.sleep(120)  # still here, so the installer stopped before changing anything
            self.notes["updates"] = "This update has to be installed from Terminal. Ask Claude for the line to paste."
            self.push()

    async def refresh_garmin(self, force: bool = False) -> None:
        if not garmin.connected() or (not force and time.monotonic() - self.garmin_read < 900 and self.garmin_read):
            return
        self.garmin_read = time.monotonic()
        try:
            self.store.data["garmin"] = await asyncio.to_thread(garmin.read)
            self.garmin_error = ""
            self.updated["garmin"] = time.time()
            self.store.save()
        except Exception as e:
            print(f"[garmin] {type(e).__name__}")
            self.garmin_error = "Couldn't read Garmin. If this keeps happening, connect it again."
        self.push()

    async def garmin_login(self, email: str = "", password: str = "", code: str = "") -> None:
        try:
            if code:
                await asyncio.to_thread(garmin.finish_login, code)
            elif await asyncio.to_thread(garmin.login, email, password):
                self.garmin_error = "code"  # the screen asks for the security code
                self.push()
                return
        except Exception as e:
            print(f"[garmin] {type(e).__name__}")
            self.garmin_error = "Garmin didn't accept that. Check it and try again in a few minutes."
            self.push()
            return
        await self.refresh_training(force=True)

    async def keep_fresh(self) -> None:
        """Each source on its own clock, so a slow one never holds up the others."""
        async def every(minutes, work):
            while True:
                try:
                    await work()
                except Exception as e:  # one bad read doesn't stop the next
                    print(f"[refresh] {type(e).__name__}")
                started = time.monotonic()
                # Looks again every so often, so a new pace or the end of the night counts straight away.
                while time.monotonic() - started < 60 * (max(minutes(), 60) if datetime.now().hour in config.QUIET else minutes()):
                    await asyncio.sleep(20)

        async def train():
            await self.refresh_training()
            self.start(training.look(self))
        pace = lambda: self.store.data["pace"]
        await asyncio.gather(every(lambda: config.TEXTS, lambda: self.refresh_messages("texts")), every(pace, lambda: self.refresh_messages("mail")), every(lambda: config.CANVAS, self.refresh_canvas),
                             every(lambda: config.TRAINING, train), every(pace, self.refresh_gmail), every(lambda: 60, self.refresh_calendar),
                             every(lambda: 60, self.check_updates))

    # --- the speaking voice ---

    def _speech_changed(self) -> None:  # called from the voice thread
        if self.loop:
            self.loop.call_soon_threadsafe(self.push)

    async def set_speech(self, key: str | None = None, voice_id: str | None = None) -> None:
        """Save the choice, then speak a line so you can hear it."""
        self.speech.save(key, voice_id)
        await asyncio.to_thread(self.speech.load_voices)
        player = await asyncio.to_thread(self.speech.start, SAMPLE)
        self.push()
        await asyncio.to_thread(player.wait)
        self.push()

    async def begin(self, voice: bool = True) -> None:
        self.loop = asyncio.get_running_loop()
        self.welcome()
        self.sort_classes()
        self.start(asyncio.to_thread(self.speech.load_voices))
        if voice:
            self.start(asyncio.to_thread(self.speech.prepare))
        self.start(self.keep_fresh())
        if voice:
            threading.Thread(target=self.run_voice, args=(asyncio.get_running_loop(),), daemon=True).start()
        else:
            self.voice_status = "off"
