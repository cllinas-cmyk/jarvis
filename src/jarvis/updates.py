"""Updates Jarvis from its own GitHub page, when you click Update.

It checks for a newer version a few times a day but never installs one by itself. install.sh does the work and puts the
old version back if anything goes wrong.
"""
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import zipfile

import requests

from . import config

RAW = "https://raw.githubusercontent.com"
ZIPS = "https://codeload.github.com"
MAX_BYTES = 60_000_000


def _numbers(v: str) -> tuple[int, ...]:
    return tuple(int(n) for n in v.split("."))


def current() -> str:
    return re.search(r'^version = "(.+)"$', (Path(__file__).parents[2] / "pyproject.toml").read_text(), re.M)[1]


def newer() -> str:
    """The version waiting on GitHub, or '' if you have the latest."""
    page = requests.get(f"{RAW}/{config.UPDATES}/main/pyproject.toml", timeout=20)
    if page.status_code == 404:
        raise ValueError("I can't find Jarvis's GitHub page. Check that it's still there and public.")
    page.raise_for_status()
    name, found = re.search(r'^name = "jarvis"$', page.text, re.M), re.search(r'^version = "(\d+(?:\.\d+)*)"$', page.text, re.M)
    if not name or not found:
        raise ValueError("That GitHub page isn't Jarvis.")
    return found[1] if _numbers(found[1]) > _numbers(current()) else ""


def install() -> None:
    """Download the new version and start its installer, which closes and reopens Jarvis."""
    with requests.get(f"{ZIPS}/{config.UPDATES}/zip/refs/heads/main", timeout=60, stream=True) as page:
        page.raise_for_status()
        data = b""
        for chunk in page.iter_content(1 << 16):
            data += chunk
            if len(data) > MAX_BYTES:
                raise ValueError("That update is too big to be right, so I stopped.")
    folder = config.folder("update")
    shutil.rmtree(folder)
    folder = config.folder("update")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        z.extractall(folder)
    installers = list(folder.glob("*/install.sh"))
    if len(installers) != 1:
        raise ValueError("That update is missing its installer, so I left everything alone.")
    with open(config.HOME / "update.txt", "w") as log:
        subprocess.Popen(["/bin/bash", str(installers[0])], env=os.environ | {"JARVIS_UPDATE": "1"}, stdin=subprocess.DEVNULL,
                         stdout=log, stderr=log, start_new_session=True)  # it outlives this Jarvis, which it closes
