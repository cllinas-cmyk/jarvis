"""Where Jarvis keeps its private files, and the settings you may want to tweak."""
import os
from pathlib import Path

HOME = Path(os.environ.get("JARVIS_HOME", Path.home() / ".jarvis"))
PORT = 8765
WHISPER_MODEL = "base.en"     # "small.en" is more accurate but slower
WAKE_THRESHOLD = 0.5          # raise if it wakes by accident, lower if it misses you
CONVERSATION_TIMEOUT = 600    # seconds of quiet before Jarvis starts a fresh conversation
CONFIRM_TIMEOUT = 300         # an unanswered yes/no counts as no
CANVAS_ADDRESS = "https://udel.instructure.com"
UPDATES = "cllinas-cmyk/jarvis"  # the GitHub page new versions come from
REFRESH_SECONDS = 3600        # how often WHOOP, Garmin, Canvas, the calendar and messages are re-read
STRAVA_SECONDS = 6 * 3600     # how often Strava's website is looked at, if you turned that on


def folder(name: str = "") -> Path:
    """A private folder under ~/.jarvis, created if needed."""
    path = HOME / name
    for p in (HOME, path):
        p.mkdir(parents=True, exist_ok=True)
        p.chmod(0o700)
    return path


def write_private(path: Path, text: str) -> None:
    """Replace a file in one step, readable only by this user."""
    folder()
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.replace(tmp, path)
