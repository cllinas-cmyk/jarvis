"""Starts Jarvis and opens its window.

  jarvis              start (signs in to Claude first if needed)
  jarvis --show       bring back the window of a Jarvis that's already running
  jarvis --sign-in    only sign in to Claude
  jarvis --no-voice   start without the microphone
"""
import argparse
import asyncio
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

from aiohttp import WSMsgType, web
import claude_agent_sdk

from . import config, files, notebook, training
from .hub import Hub
from .store import school_item

WEB = Path(__file__).parent / "web"
HUB = web.AppKey("hub", Hub)
URL = f"http://127.0.0.1:{config.PORT}"


class Window:
    """Jarvis's own window, in a separate process because macOS wants windows on the main thread."""

    def __init__(self):
        self.process: subprocess.Popen | None = None

    def show(self) -> None:
        self.close()
        self.process = process = subprocess.Popen([sys.executable, "-m", "jarvis.window", URL])

        def watch():
            if process.wait() and process is self.process:  # no window on this Mac? use the browser
                subprocess.run(["open", URL])
        threading.Thread(target=watch, daemon=True).start()

    def close(self) -> None:
        process, self.process = self.process, None
        if process and process.poll() is None:
            process.terminate()


WINDOW = web.AppKey("window", Window)


OWN = re.compile(r"/((editor|pages)\.js|picture/)")  # parts of the page, which browsers fetch without an Origin


@web.middleware
async def only_this_mac(request: web.Request, handler):
    """Refuse requests that come from other websites open in the browser."""
    port = request.transport.get_extra_info("sockname")[1]
    allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
    origin = request.headers.get("Origin")
    if request.host not in allowed or (origin is not None and origin.removeprefix("http://") not in allowed) \
            or (origin is None and request.path != "/" and not (OWN.match(request.path) and request.headers.get("Sec-Fetch-Site", "same-origin") == "same-origin")):
        raise web.HTTPForbidden()
    response = await handler(request)
    if not response.prepared:
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'unsafe-inline'; "
            f"connect-src 'self' ws://127.0.0.1:{port} ws://localhost:{port}; img-src 'self' data:; frame-ancestors 'none'")
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    return response


async def page(_):
    return web.FileResponse(WEB / "index.html")


async def script(request: web.Request):
    return web.FileResponse(WEB / request.path[1:])


async def picture(request: web.Request):
    name = request.match_info["name"]
    path = config.folder("pictures") / name
    if not files.PICTURE.fullmatch(name) or not path.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(path, headers={"Content-Type": files.IMAGES[path.suffix]})


async def upload(request: web.Request):
    part = await (await request.multipart()).next()
    data = bytearray()
    while chunk := await part.read_chunk(1 << 16):
        data += chunk
        if len(data) > files.MAX_BYTES:
            return web.json_response({"error": "That file is over 20 MB. If it's your Strava archive, use Connections, Strava instead."}, status=400)
    named = (part.filename or "").lower()
    if page_id := request.query.get("page"):  # dropped on one of your pages, so it just stays there
        hub = request.app[HUB]
        try:
            page = hub.notebook.get(page_id)
            if named.endswith((".heic", *files.IMAGES)):
                return web.json_response({"picture": f"/picture/{files.save_picture(named, bytes(data))}"})
            name = files.save(part.filename or "file", bytes(data), fresh=True)
        except ValueError as e:
            return web.json_response({"error": str(e)}, status=400)
        except (OSError, subprocess.CalledProcessError):
            return web.json_response({"error": "I couldn't open that picture. Try a PNG or JPG."}, status=400)
        hub.notebook.change(page_id, files=[*(f for f in page["files"] if f != name), name])
        hub.push()
        return web.json_response({"name": name})
    if named.endswith(".zip") or (named.endswith(".csv") and data[:200].lstrip(b"\xef\xbb\xbf").startswith(b"Activity ID,Activity Date")):
        with tempfile.TemporaryDirectory(dir=config.folder()) as folder:
            path = Path(folder) / ("activities" + named[-4:])
            path.write_bytes(data)
            await request.app[HUB].connect_strava(path)
        problem = request.app[HUB].notes.get("strava")
        return web.json_response({"error": problem} if problem else {"name": "your Strava history"}, status=400 if problem else 200)
    try:
        name = files.save(part.filename or "file", bytes(data))
    except ValueError as e:
        return web.json_response({"error": str(e)}, status=400)
    hub = request.app[HUB]
    if request.query.get("for") == "plan":
        hub.start(hub.use_plan(name))
        return web.json_response({"name": name})
    if name in hub.store.data["plan_files"]:
        hub.store.data["plan_files"].remove(name)
    hub.start(hub.ask(f"I dropped in a file: {name}. If it's a training plan, ask if I want it as my plan. "
                      "If it's for school or work and has dates in it, find them and propose them. Otherwise say what it is and offer to help me study it.", file=name, shown=f"Here's {name}"))
    return web.json_response({"name": name})


async def socket(request: web.Request):
    hub, ws = request.app[HUB], web.WebSocketResponse(heartbeat=30)
    await ws.prepare(request)
    hub.sockets.add(ws)
    await ws.send_str(json.dumps(hub.snapshot()))
    try:
        async for message in ws:
            if message.type == WSMsgType.TEXT:
                m = json.loads(message.data)
                try:
                    if not await pages(hub, m, ws):
                        await handle(hub, m)
                except (ValueError, KeyError) as e:  # say what's wrong and keep going
                    await ws.send_str(json.dumps({"now": "oops", "text": str(e) if isinstance(e, ValueError) else "That didn't work. Try again."}))
    finally:
        hub.sockets.discard(ws)
    return ws


async def show(request: web.Request):
    request.app[WINDOW].show()
    return web.Response()


async def pages(hub: Hub, m: dict, ws) -> bool:
    """Your pages and the School tab. Returns whether the message was for them."""
    book, store = hub.notebook, hub.store

    async def tell(**what):
        await ws.send_str(json.dumps(what))
    match m.get("type"):
        case "page_open":
            if m["id"] in book.pages:
                await tell(now="page", page=book.view(m["id"]))
            return True
        case "page_save":  # sent as you type, so it doesn't redraw everything
            page = book.pages.get(m["id"])
            ok = bool(page) and book.write(m["id"], m["doc"], int(m["base"]))
            await tell(now="saved", id=m["id"], ok=ok, n=m["n"], version=page["version"] if page else 0)
            if ok:
                hub.tell({"now": "changed", "id": m["id"], "version": page["version"]}, but=ws)
            return True
        case "page_new":
            icon, text = notebook.TEMPLATES.get(m.get("template"), ("", ""))
            book.create(str(m.get("title") or ""), str(m.get("parent") or ""), str(m.get("kind") or "page"), str(m.get("icon") or icon),
                        m.get("doc") or notebook.to_doc(text), str(m["id"]), str(m.get("course") or ""))
        case "page_change":
            book.change(m["id"], **{k: m[k] for k in ("title", "icon", "star", "parent", "order", "info", "files", "course", "kind") if k in m})
        case "page_trash":
            book.trash(m["id"])
        case "page_restore":
            book.restore(m["id"])
        case "page_destroy":
            book.destroy(m["id"])
        case "page_back":
            book.go_back(m["id"], float(m["at"]))
            hub.page_changed(m["id"])
        case "page_fill" if notebook.empty(book.get(m["id"])["doc"]):  # start an empty page from a template
            icon, text = notebook.TEMPLATES[m["template"]]
            book.write(m["id"], notebook.to_doc(text))
            book.change(m["id"], icon=book.pages[m["id"]]["icon"] or icon)
            hub.page_changed(m["id"])
        case "jot":
            page = next((p for p in book.pages.values() if p["title"] == "Quick notes" and not p["trashed"]), None) or book.create("Quick notes", icon="⚡")
            hub.page_changed(page["id"], added=book.append(page["id"], "- [ ] " + " ".join(str(m["text"]).split())[:1000]))
        case "find":
            await tell(now="found", words=m["words"], pages=book.search(str(m["words"])))
            return True
        case "item_save":
            item = school_item(m)
            if m.get("id"):
                store.change(m["id"], item)
            elif not store.add([item]):
                raise ValueError("That's already on your list.")
        case "item_off":
            store.take_off(m["id"])
        case "item_back":
            store.put_back(m["id"])
        case "link" if re.match(r"https?://|mailto:", m["url"]):  # a link you clicked in your own writing
            hub.start(asyncio.to_thread(hub.open_url, m["url"]))
            return True
        case "file_open" if m["name"] in files.names():
            subprocess.Popen(["open", str(config.folder("files") / m["name"])])
            return True
        case "file_off":
            files.put_away(str(m["name"]))
        case "file_back":
            files.bring_back(str(m["name"]))
        case _:
            return False
    hub.push()
    return True


async def handle(hub: Hub, m: dict) -> None:
    match m.get("type"):
        case "ask" if m["text"].strip():
            hub.start(hub.ask(m["text"].strip(), coaching=bool(m.get("coach")), page=str(m.get("page") or "")))
        case "plan":
            hub.start(hub.build_plan(m["answers"]))
        case "checkin":
            hub.start(hub.check_in(str(m["date"]), int(m["effort"]), str(m.get("pain") or "")))
        case "suggestion":
            hub.start(training.answer(hub, str(m["id"]), bool(m["yes"])))
        case "answer":
            hub.answer(m["id"], m["value"])
        case "done":
            hub.store.set_done(m["id"], bool(m["done"]))
            hub.push()
        case "stop":
            await hub.stop()
        case "talk" if hub.voice:
            hub.voice.talk.set()
        case "mute":
            hub.set_muted(bool(m["muted"]))
        case "close_panel":
            hub.panel = None
            hub.push()
        case "canvas":
            hub.start(hub.set_canvas(m["url"]))
        case "garmin":
            hub.start(hub.garmin_login(m.get("email", ""), m.get("password", ""), m.get("code", "")))
        case "speech_key":
            hub.start(hub.set_speech(key=str(m["key"])))
        case "speech_voice" if any(v["id"] == m["id"] for v in hub.speech.voices):
            hub.start(hub.set_speech(voice_id=m["id"]))
        case "connect_canvas":
            hub.start(hub.connect_canvas_site(m["url"]))
        case "connect_site":
            hub.start(hub.connect_site(m["name"], m["url"], bool(m["work"]), m.get("user") or "", m.get("password") or ""))
        case "remove_site":
            hub.remove_site(m["name"])
        case "whoop":
            hub.start(hub.connect_whoop(m["id"], m["secret"]))
        case "whoop_address":
            hub.start(hub.finish_whoop(m["address"]))
        case "strava":
            hub.start(hub.connect_strava())
        case "strava_site":
            hub.start(hub.connect_strava_site(m.get("user") or "", m.get("password") or ""))
        case "check_updates":
            hub.start(hub.check_updates())
        case "install_update":
            hub.start(hub.install_update())
        case "strava_off":
            hub.start(hub.disconnect_strava())
        case "open" if any(m["url"] == v["url"] for v in (hub.videos or {}).get("found", [])):
            hub.start(asyncio.to_thread(hub.open_url, m["url"]))
        case "connect_app" if m["name"] in ("mail", "texts"):
            hub.start(hub.connect_app(m["name"]))
        case "hide_setup":
            hub.store.data["setup_hidden"] = True
            hub.store.save()
            hub.push()
        case "pace":
            hub.set_pace(int(m["minutes"]))
        case "look_mail" if time.time() - hub.updated.get("mail", 0) > 300:
            hub.start(hub.refresh_gmail())
            hub.start(hub.refresh_messages())
        case "show_calendar":
            hub.show_calendar(str(m["name"]), bool(m["on"]))
        case "use_plan":
            hub.start(hub.use_plan(str(m["name"])))
        case "hide":
            hub.hide(str(m["id"]))
        case "privacy":  # opens the exact page in System Settings
            subprocess.Popen(["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles"])
        case "refresh":
            hub.start(hub.refresh_canvas())
            hub.start(hub.refresh_calendar())
            hub.start(hub.refresh_gmail())
            hub.start(hub.refresh_training(force=True))
            hub.start(hub.refresh_messages())


def make_app(hub: Hub, voice: bool = True) -> web.Application:
    app = web.Application(middlewares=[only_this_mac], client_max_size=files.MAX_BYTES + 100_000)
    app[HUB], app[WINDOW] = hub, Window()
    app.add_routes([web.get("/", page), web.get("/ws", socket), web.get("/editor.js", script), web.get("/pages.js", script), web.get("/picture/{name}", picture), web.post("/upload", upload), web.post("/show", show)])

    async def start(_):
        await hub.begin(voice)

    async def stop(_):
        app[WINDOW].close()
        await hub.brain.close()
        await hub.browser.close()
        await hub.surfer.close()
    app.on_startup.append(start)
    app.on_cleanup.append(stop)
    return app


def sign_in() -> None:
    claude = str(Path(claude_agent_sdk.__file__).parent / "_bundled" / "claude")
    status = subprocess.run([claude, "auth", "status"], capture_output=True, text=True)
    try:
        signed_in = json.loads(status.stdout)["loggedIn"]
    except (ValueError, KeyError):
        signed_in = False
    if not signed_in:
        print("\nSign in to Claude in the browser window that opens. This happens once.\n")
        if subprocess.run([claude, "auth", "login", "--claudeai"]).returncode:
            sys.exit("Claude sign-in didn't finish. Open Jarvis again to retry.")


def show_running() -> bool:
    try:
        request = urllib.request.Request(URL + "/show", method="POST", headers={"Origin": URL})
        return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=5).status == 200
    except OSError:
        return False


def main() -> None:
    parser = argparse.ArgumentParser(prog="jarvis", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    for flag in ("--no-voice", "--show", "--sign-in"):
        parser.add_argument(flag, action="store_true")
    args = parser.parse_args()
    for key in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"):
        os.environ.pop(key, None)  # use the Claude sign-in, which carries your connected apps
    if args.show and show_running():
        return
    sign_in()
    if args.sign_in:
        return
    pid = config.folder() / "pid"

    def ready(*_):
        pid.write_text(str(os.getpid()))
        print(f"Jarvis is running at {URL}", flush=True)
        app[WINDOW].show()
    app = make_app(Hub(), voice=not args.no_voice)
    try:
        web.run_app(app, host="127.0.0.1", port=config.PORT, print=ready, access_log=None)
    except OSError:
        show_running()
        sys.exit("Jarvis is already running. I opened its window.")
