"""The window Jarvis uses to do things on the web for you, while you watch.

It's a separate browser from the one holding your Strava, Canvas and work sign-ins, so a bad page can't reach those.
What it may click and type is decided in tools.py.
"""
import asyncio
import base64
import json
import re
import sys

import requests

from . import config
from .browser import BrowserError

HEADED = True  # tests turn this off
SECRET = re.compile(r"passw|passcode|\bpin\b|card.?num|cc-|cvv|cvc|security.?code|one-time|otp|\bssn\b|social.?sec|routing|account.?num|iban", re.I)
LOOK = """() => {
  document.querySelectorAll('[data-jarvis]').forEach(e => e.removeAttribute('data-jarvis'));
  const seen = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e); return r.width > 1 && r.height > 1 && s.visibility !== 'hidden'; };
  const near = r => r.bottom > -200 && r.top < innerHeight * 2.5;
  const found = [...document.querySelectorAll('a[href], button, input:not([type=hidden]), textarea, select, [role=button], [role=tab], [role=menuitem], [role=option], [role=checkbox], [contenteditable=true]')]
    .filter(e => seen(e) && near(e.getBoundingClientRect())).slice(0, 150);
  return found.map((e, n) => {
    e.setAttribute('data-jarvis', n);
    const field = e.matches('input:not([type=button]):not([type=submit]):not([type=checkbox]):not([type=radio]), textarea, select, [contenteditable=true]');
    const label = e.labels && e.labels[0] ? [...e.labels[0].childNodes].filter(c => !c.contains(e)).map(c => c.textContent).join(' ') : '';
    const text = ((e.tagName === 'SELECT' ? '' : e.innerText) || e.getAttribute('aria-label') || label || e.placeholder || e.title || (field ? e.name : e.value) || '').trim().replace(/\\s+/g, ' ').slice(0, 90) + (e.tagName === 'SELECT' ? ' (choices: ' + [...e.options].slice(0, 40).map(o => o.text.trim()).join('; ') + ')' : '');
    const about = [e.type, e.name, e.id, e.autocomplete, e.placeholder, e.getAttribute('role'), e.getAttribute('aria-label'), text].join(' ');
    return {n, text, kind: field ? 'field' : e.tagName === 'A' ? 'link' : 'button', url: e.tagName === 'A' ? e.href : '', about,
      posts: !!(e.form && e.form.method === 'post' && (e.type === 'submit' || e.type === 'image'))};
  }).filter(e => e.text || e.kind === 'field');
}"""


class Surfer:
    def __init__(self):
        self.lock = asyncio.Lock()
        self.play = self.context = self.page = None
        self.controls: dict[int, dict] = {}

    async def _ready(self):
        if self.context is None:
            from playwright.async_api import Error, async_playwright
            self.play = await async_playwright().start()
            try:
                self.context = await self.play.chromium.launch_persistent_context(
                    str(config.folder("web")), headless=not HEADED, channel="chromium", accept_downloads=False,
                    chromium_sandbox=sys.platform == "darwin", viewport=None if HEADED else {"width": 1280, "height": 900})
            except Error as e:
                print(f"[web] {e}")
                await self.play.stop()
                self.play = None
                raise BrowserError("My web browser isn't installed right. Run the Jarvis installer again.") from e
            self.context.on("close", lambda *_: self._gone())
        if self.page is None or self.page.is_closed():
            self.page = self.context.pages[-1] if self.context.pages else await self.context.new_page()
        return self.page

    def _gone(self) -> None:  # they quit the window
        self.context = self.page = None
        self.controls = {}

    async def close(self) -> None:
        async with self.lock:
            context, play, self.context, self.play, self.page = self.context, self.play, None, None, None
            for thing, end in ((context, "close"), (play, "stop")):
                if thing:
                    try:
                        await getattr(thing, end)()
                    except Exception as e:
                        print(f"[web] while closing: {type(e).__name__}")

    async def _look(self) -> dict:
        page = self.page
        try:
            await page.wait_for_load_state("networkidle", timeout=4000)
        except Exception:
            pass  # busy pages never go quiet
        try:
            controls = await page.evaluate(LOOK)
            text = await page.evaluate("() => document.body ? document.body.innerText : ''")
            image = await page.screenshot(type="jpeg", quality=50)
        except Exception as e:
            raise BrowserError("I lost that page. It may have been closed.") from e
        self.controls = {c["n"]: c for c in controls}
        return {"url": page.url, "title": await page.title(), "text": re.sub(r"\n\s*\n+", "\n", text)[:12_000],
                "controls": [{k: c[k] for k in ("n", "kind", "text") if c[k] != ""} for c in controls],
                "image": base64.b64encode(image).decode()}

    async def open(self, url: str) -> dict:
        async with self.lock:
            page = await self._ready()
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
                await page.bring_to_front()
            except Exception as e:
                raise BrowserError("That page didn't load.") from e
            return await self._look()

    def control(self, n: int) -> dict:
        if n not in self.controls or not self.page or self.page.is_closed():
            raise BrowserError("That's not on the page any more. Look at the page again.")
        return self.controls[n]

    def _spot(self, n: int):
        self.control(n)
        return self.page.locator(f'[data-jarvis="{n}"]').first

    async def click(self, n: int) -> dict:
        async with self.lock:
            before = set(self.context.pages) if self.context else set()
            try:
                await self._spot(n).click(timeout=8000)
                await self.page.wait_for_timeout(700)
            except BrowserError:
                raise
            except Exception as e:
                raise BrowserError("I couldn't click that. Something may be covering it.") from e
            for extra in set(self.context.pages) - before:
                self.page = extra
            return await self._look()

    async def type(self, n: int, text: str, enter: bool) -> dict:
        async with self.lock:
            spot = self._spot(n)
            try:
                if await spot.evaluate("e => e.tagName === 'SELECT'"):
                    await spot.select_option(label=text, timeout=5000)
                else:
                    await spot.fill(text, timeout=5000)
                    if enter:
                        await spot.press("Enter")
                        await self.page.wait_for_timeout(900)
            except Exception as e:
                raise BrowserError("I couldn't type there.") from e
            return await self._look()

    async def look(self, scroll: str = "") -> dict:
        async with self.lock:
            if not self.page or self.page.is_closed():
                raise BrowserError("No page is open.")
            if scroll == "back":
                await self.page.go_back(wait_until="domcontentloaded", timeout=20_000)
            elif scroll:
                await self.page.evaluate("d => scrollBy(0, innerHeight * .85 * d)", -1 if scroll == "up" else 1)
                await self.page.wait_for_timeout(400)
            return await self._look()


def videos(words: str) -> list[dict]:
    """YouTube's search results, read from its results page."""
    page = requests.get("https://www.youtube.com/results", params={"search_query": words, "hl": "en"}, timeout=20,
                        headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en-US"})
    page.raise_for_status()
    start = re.search(r"ytInitialData\s*=\s*", page.text)
    if not start:
        raise ValueError("YouTube didn't answer in a way I understand. Try again in a minute.")
    data, found = json.JSONDecoder().raw_decode(page.text, start.end())[0], []

    def walk(part):
        if isinstance(part, list):
            for p in part:
                walk(p)
        elif isinstance(part, dict):
            if v := part.get("videoRenderer"):
                said = lambda key: (v.get(key) or {}).get("simpleText") or "".join(r.get("text", "") for r in (v.get(key) or {}).get("runs", []))
                if re.fullmatch(r"[\w-]{11}", v.get("videoId", "")):
                    found.append({"title": said("title"), "channel": said("ownerText"), "length": said("lengthText") or "live",
                                  "views": said("viewCountText"), "posted": said("publishedTimeText"),
                                  "url": f"https://www.youtube.com/watch?v={v['videoId']}"})
            else:
                for p in part.values():
                    walk(p)
    walk(data)
    return found[:8]
