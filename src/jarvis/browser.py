"""Jarvis's own web browser, for sites you sign in to yourself.

You sign in to the real site in a real browser window. Jarvis keeps the site's sign-in cookies in ~/.jarvis, which is
what lets it look again later. If you also save a login (logins.py), it can sign back in when a site signs you out.
"""
import asyncio
import base64
import json
import re
import sys
from urllib.parse import urlsplit

from . import config

ALLOW_HTTP = False  # tests only
RISKY = re.compile(r"\b(log ?out|sign ?out|delete|remove|submit|drop|accept|decline|confirm|pay|buy|order|swap|trade|"
                   r"offer|claim|request|clock|punch|approve|cancel|save|send|post|apply|start|take)\b", re.I)
LOOK = """() => {
  const seen = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const label = e => (e.innerText || e.getAttribute('aria-label') || e.title || '').trim().replace(/\\s+/g, ' ').slice(0, 80);
  return [...document.querySelectorAll('a[href], button, [role=button], [role=tab]')].filter(seen).map(e =>
    ({text: label(e), url: e.tagName === 'A' ? e.href : ''})).filter(e => e.text).slice(0, 120);
}"""


class BrowserError(ValueError):
    """Something to tell the user, in plain words."""


class SignedOut(BrowserError):
    pass


def clean_address(address: str) -> str:
    address = address.strip()
    if "://" not in address:
        address = "https://" + address
    parts = urlsplit(address)
    if not parts.hostname or "." not in parts.hostname or parts.scheme != "https" and not ALLOW_HTTP:
        raise BrowserError("That doesn't look like a website address. Copy it from the top of your browser.")
    return address


def on_site(url: str, hosts: list[str]) -> bool:
    host = (urlsplit(url).hostname or "").removeprefix("www.")
    return any(host == h or host.endswith("." + h) for h in hosts)


def host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").removeprefix("www.")


class Browser:
    def __init__(self):
        self.lock = asyncio.Lock()
        self.play = self.context = self.page = None
        self.headed = self.signing_in = False
        self.closer: asyncio.TimerHandle | None = None

    @property
    def cookies(self):
        return config.folder("browser") / "session.json"

    async def _open(self, headed: bool) -> None:
        if self.context and self.headed == headed:
            return
        await self._close()
        from playwright.async_api import Error, async_playwright
        self.play = await async_playwright().start()
        try:
            self.context = await self.play.chromium.launch_persistent_context(
                str(config.folder("browser") / "profile"), headless=not headed, channel="chromium",
                accept_downloads=False,
                chromium_sandbox=sys.platform == "darwin",  # off by default in this library
                viewport=None if headed else {"width": 1280, "height": 1500})
        except Error as e:
            print(f"[browser] {e}")
            await self._close()
            raise BrowserError("My web browser isn't installed right. Run the Jarvis installer again.") from e
        self.headed = headed
        if self.cookies.exists():  # browsers drop session cookies on closing, and most sign-ins are those
            await self.context.add_cookies(json.loads(self.cookies.read_text()))

    async def _keep_cookies(self) -> None:
        session = [c for c in await self.context.cookies() if c.get("expires", -1) == -1]
        config.write_private(self.cookies, json.dumps(session))

    async def _close(self) -> None:
        context, play, self.context, self.play, self.page = self.context, self.play, None, None, None
        for thing, close in ((context, "close"), (play, "stop")):
            if thing:
                try:
                    await getattr(thing, close)()
                except Exception as e:
                    print(f"[browser] while closing: {type(e).__name__}")

    async def close(self) -> None:
        async with self.lock:
            await self._close()

    def _close_later(self) -> None:
        if self.closer:
            self.closer.cancel()
        self.closer = asyncio.get_running_loop().call_later(180, lambda: asyncio.ensure_future(self.close()))

    async def _fill_login(self, page, hosts: list[str], login: tuple[str, str]) -> bool:
        """Type a saved login into this site's own sign-in form. False if the page wants something else, like a code."""
        user, password = login
        name = page.locator("input[type=email]:visible, input[autocomplete=username]:visible, input[name*=user i]:visible, "
                            "input[name*=email i]:visible, input[id*=user i]:visible, input[id*=email i]:visible")
        secret = page.locator("input[type=password]:visible")
        named = False
        for _ in range(5):
            # Checked each time, because a sign-in can hop to another site, and this login isn't for that one.
            if not on_site(page.url, hosts) or not (page.url.startswith("https://") or ALLOW_HTTP):
                return False
            if await secret.count():
                if await name.count() and not await name.first.input_value():
                    await name.first.fill(user)
                await secret.first.fill(password)
                await secret.first.press("Enter")
                try:
                    await secret.first.wait_for(state="hidden", timeout=12_000)
                except Exception:
                    return False  # wrong password, or a check only a person can do
                return True
            if await name.count() and not named:
                named = True
                await name.first.fill(user)
                await name.first.press("Enter")
            else:
                other = page.get_by_role("button", name=re.compile("password", re.I)).or_(
                    page.get_by_role("link", name=re.compile(r"(use|with|enter).*password", re.I)))
                if await other.count():
                    await other.first.click()
            await page.wait_for_timeout(1800)
        return False

    async def log_in(self, url: str, hosts: list[str], login: tuple[str, str]) -> bool:
        """Sign back in quietly, with no window."""
        async with self.lock:
            await self._ready()
            page = await self.context.new_page()
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
                done = await self._fill_login(page, hosts, login)
                await page.wait_for_timeout(1500)
                await self._keep_cookies()
                return done
            except Exception as e:
                print(f"[browser] sign-in: {type(e).__name__}")
                return False
            finally:
                await page.close()

    async def sign_in(self, url: str, login: tuple[str, str] | None = None, done: str = "") -> str:
        """Open a window for the user to sign in. Returns the page they ended on when they close it.

        With `done`, it closes on reaching a page whose address matches it. `login` is filled in for them.
        """
        if self.signing_in:
            raise BrowserError("A sign-in window is already open.")
        self.signing_in = True
        try:
            async with self.lock:
                await self._open(headed=True)
                page = self.context.pages[0] if self.context.pages else await self.context.new_page()
                last = url
                try:
                    await page.goto(url)
                    if login:
                        await self._fill_login(page, [host_of(url)], login)
                except Exception as e:  # the window stays open, so they can retry in it
                    print(f"[browser] {type(e).__name__}")
                try:
                    while self.context.pages:
                        here = self.context.pages[-1].url
                        last = here if here.startswith("http") else last
                        await self._keep_cookies()
                        if done and re.match(done, here):
                            await asyncio.sleep(1.5)
                            await self._keep_cookies()
                            break
                        await asyncio.sleep(0.7)
                except Exception:
                    pass  # they closed it mid-look
                await self._close()
                return last.split("?")[0].split("#")[0]
        finally:
            self.signing_in = False

    async def _ready(self) -> None:
        if self.signing_in:
            raise BrowserError("Finish signing in and close that window first.")
        await self._open(headed=False)
        self._close_later()

    async def json(self, url: str, **headers):
        """One read-only request with the user's sign-in. None if signed out or not allowed."""
        async with self.lock:
            await self._ready()
            response = await self.context.request.get(url, headers={"Accept": "application/json", **headers}, timeout=30_000)
            await self._keep_cookies()
            if response.status in (401, 403, 404) or "json" not in response.headers.get("content-type", ""):
                return None
            if not response.ok:
                raise BrowserError(f"The site answered with error {response.status}.")
            return json.loads((await response.text()).removeprefix("while(1);"))

    async def download(self, url: str) -> bytes | None:
        async with self.lock:
            await self._ready()
            response = await self.context.request.get(url, timeout=60_000)
            return await response.body() if response.ok else None

    async def _look(self, hosts: list[str]) -> dict:
        try:
            await self.page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:
            pass  # some pages never go quiet
        if not on_site(self.page.url, hosts):
            raise SignedOut(f"That took me to {host_of(self.page.url)}, so you've probably been signed out. "
                               "Click Sign in next to it in Connections.")
        if await self.page.locator("input[type=password]:visible").count():
            raise SignedOut("That site has signed you out. Click Sign in next to it in Connections.")
        text = "\n".join([await f.evaluate("() => document.body ? document.body.innerText : ''")
                          for f in self.page.frames if f == self.page.main_frame or on_site(f.url, hosts)])
        controls = await self.page.evaluate(LOOK)
        image = await self.page.screenshot(type="jpeg", quality=60)
        await self._keep_cookies()
        return {"url": self.page.url, "title": await self.page.title(), "text": re.sub(r"\n\s*\n+", "\n", text)[:20_000],
                "controls": controls, "image": base64.b64encode(image).decode()}

    async def read(self, url: str, hosts: list[str]) -> dict:
        async with self.lock:
            await self._ready()
            self.page = self.page or await self.context.new_page()
            try:
                await self.page.goto(url, wait_until="domcontentloaded", timeout=30_000)
            except Exception as e:
                raise BrowserError("That page didn't load.") from e
            return await self._look(hosts)

    async def click(self, text: str, hosts: list[str]) -> dict:
        async with self.lock:
            if not self.page:
                raise BrowserError("Open the page first.")
            self._close_later()
            before = set(self.context.pages)
            spot = self.page.locator("a, button, [role=button], [role=tab]").filter(
                has_text=re.compile(rf"^\s*{re.escape(text)}\s*$"))
            if not await spot.count():
                spot = self.page.get_by_label(text, exact=True)
            if not await spot.count():
                raise BrowserError(f"There's nothing called {text} to click.")
            await spot.first.click(timeout=8000)
            await self.page.wait_for_timeout(600)
            for extra in set(self.context.pages) - before:
                self.page = extra
            return await self._look(hosts)

