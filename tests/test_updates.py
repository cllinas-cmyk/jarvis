"""Updating from GitHub, with the real installer and pretend Mac tools."""
import asyncio
import io
import json
import os
from pathlib import Path
import shutil
import zipfile

import pytest

from jarvis import config, updates
from jarvis.brain import find_mail
from jarvis.hub import Hub

ROOT = Path(__file__).parents[1]
TOOL = r'''#!/bin/bash
n=$(basename "$0"); echo "$n $*" >> "$HOME/log"
case $n in
 uname) [ "$1" = -s ] && echo Darwin || echo arm64;;
 sw_vers) echo 15.2;; lsof|pgrep) exit 1;;
 uv) [ -e "$HOME/break-uv" ] && [ ! -e "$HOME/broke" ] && { touch "$HOME/broke"; exit 1; }; mkdir -p .venv/bin; for x in playwright python jarvis; do cp "$0" .venv/bin/$x; done;;
esac
exit 0
'''


@pytest.fixture
def mac(tmp_path, monkeypatch):
    """A Mac with Jarvis 0.0.1 installed, and a GitHub page with whatever `page` holds."""
    home, tools = tmp_path / "home", tmp_path / "bin"
    tools.mkdir()
    for name in "uname sw_vers lsof pgrep uv open osacompile plutil codesign".split():
        (tools / name).write_text(TOOL)
        (tools / name).chmod(0o755)
    app = home / "Jarvis"
    (app / "src").mkdir(parents=True)
    (app / "src" / "old.py").write_text("old")
    shutil.copy(ROOT / "Jarvis.applescript", app)
    for name in ("pyproject.toml", "uv.lock", "jarvis.sh"):
        (app / name).write_text("old")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", f"{tools}:{os.environ['PATH']}")
    monkeypatch.setattr(config, "HOME", home / ".jarvis")
    project = 'name = "jarvis"\nversion = "99.0"\n'
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        for f in [*(ROOT / "src").rglob("*"), *(ROOT / "assets").iterdir(), *(ROOT / n for n in ("uv.lock", "README.md", "jarvis.sh", "install.sh", "Jarvis.applescript"))]:
            if f.is_file() and "__pycache__" not in str(f):
                z.write(f, f"jarvis-main/{f.relative_to(ROOT)}")
        z.writestr("jarvis-main/pyproject.toml", project)
    page = {"zip": data.getvalue(), "project": project, "status": 200, "asked": []}

    class Reply:
        def __init__(self, url): self.url, self.status_code, self.text = url, page["status"], page["project"]
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def raise_for_status(self): pass
        def iter_content(self, n): yield page["zip"]
    monkeypatch.setattr(updates.requests, "get", lambda url, **k: page["asked"].append(url) or Reply(url))
    page["home"] = home
    return page


async def finished(home, word):
    for _ in range(100):
        await asyncio.sleep(0.1)
        if word in (home / ".jarvis/update.txt").read_text():
            await asyncio.sleep(0.3)
            return
    raise AssertionError((home / ".jarvis/update.txt").read_text())


async def test_update_from_github(mac):
    home, hub = mac["home"], Hub()
    hub.push = lambda: None
    await hub.check_updates()
    assert hub.update == "99.0" and "updates" not in hub.notes
    updates.install()
    await finished(home, "Updated.")
    assert "99.0" in (home / "Jarvis/pyproject.toml").read_text() and (home / "Jarvis/src/jarvis/app.py").exists()
    assert not (home / "Jarvis/src/old.py").exists()
    log = (home / "log").read_text()
    assert "open " in log and "osacompile" not in log and "--sign-in" not in log  # nothing the Mac would ask about
    assert mac["asked"][-1] == "https://codeload.github.com/cllinas-cmyk/jarvis/zip/refs/heads/main"


async def test_a_failed_update_goes_back(mac):
    home = mac["home"]
    (home / "break-uv").touch()
    updates.install()
    await finished(home, "Putting the old version back")
    assert (home / "Jarvis/src/old.py").exists() and not (home / "Jarvis/src/jarvis").exists()
    assert (home / "Jarvis/pyproject.toml").read_text() == "old" and "open " in (home / "log").read_text()
    hub = Hub()
    hub.push = lambda: None
    await hub.check_updates()
    assert "old version back" in hub.notes["updates"]


async def test_update_that_changes_the_app_itself_touches_nothing(mac):
    (mac["home"] / "Jarvis/Jarvis.applescript").write_text("different")
    updates.install()
    await finished(mac["home"], "from Terminal")
    assert (mac["home"] / "Jarvis/src/old.py").exists()


def test_only_jarvis_on_github(mac):
    mac["project"] = 'name = "other"\nversion = "99.0"\n'
    with pytest.raises(ValueError, match="isn't Jarvis"):
        updates.newer()
    mac["project"] = f'name = "jarvis"\nversion = "{updates.current()}"\n'
    assert updates.newer() == ""
    mac["status"] = 404
    with pytest.raises(ValueError, match="public"):
        updates.newer()


def thread(n, day, account="me@x.test", **more):
    m = {"id": n, "date": f"2026-12-{day}T19:30:42Z", "sender": "prof@x.test", "subject": f"Mail {n}", "labelIds": ["INBOX", "UNREAD"],
         "addressDisplayNames": [{"displayName": "Prof", "emailAddress": "prof@x.test"}],
         "viewUrl": f"https://mail.google.com/mail/?authuser={account}#all/{n}"} | more
    return {"id": n, "messageCount": 1, "messages": [m]}


def test_mail_from_gmail(mac):
    mine = {**thread("c", "20"), "messages": [*thread("c", "20")["messages"], {"id": "s", "date": "2026-12-28T00:00:00Z", "sender": "me@x.test", "labelIds": ["SENT"]}]}
    out = find_mail([{"type": "text", "text": json.dumps({"threads": [thread("a", "29"), mine]})}])
    assert [(m["from"], m["subject"], m["account"], m["unread"]) for m in out] == [
        ("Prof <prof@x.test>", "Mail a", "me@x.test", True), ("Prof <prof@x.test>", "Mail c", "me@x.test", True)]
    assert find_mail("{}") == [] and find_mail("oops") == []
    hub = Hub()
    assert hub.all_mail() is None and not hub.snapshot()["mail"]
    hub.gmail = out
    hub.store.data["mail"] = True
    hub.inbox = {"messages": [out[0] | {"id": 7, "account": "School"}, out[0] | {"id": 8, "subject": "Other", "unread": False}], "unread": 900, "addresses": []}
    both = hub.all_mail()
    assert [m["subject"] for m in both["messages"]] == ["Mail a", "Other", "Mail c"] and both["unread"] == 2 and hub.snapshot()["mail"]


async def test_a_reply_says_who_gets_it(mac):
    asked = []
    hub = Hub()
    async def ask(question, detail=""): asked.append(question); return True
    hub.gate.confirm = ask
    hub.gate.saw_mail([{"type": "text", "text": json.dumps({"threads": [thread("a", "29")]})}])
    await hub.gate.check("mcp__claude_ai_Gmail__reply", {"messageId": "a", "body": "Yes", "replyAll": True})
    await hub.gate.check("mcp__claude_ai_Gmail__reply", {"messageId": "zz", "body": "Yes"})
    assert asked == ["Send the reply on screen to prof@x.test and everyone else on that email?", "Send the reply on screen?"]
