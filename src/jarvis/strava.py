"""Reads your running from Strava, two ways.

The archive: Strava gives everyone a free copy of their history.

Strava's live access for apps needs a paid subscription, but anyone can download a copy of their own account. That
copy is a ZIP with one spreadsheet, activities.csv. Only that spreadsheet is read: not routes, photos, contacts,
descriptions or private notes.

The website: a few times a day, Jarvis can look at your own training log through your own sign-in. Strava's terms don't
allow automatic reading, so this is off until you turn it on knowing that. It looks at one page, like you would.
"""
import asyncio
import csv
from datetime import datetime, timezone
import io
from pathlib import Path
import zipfile

MAX_BYTES = 200_000_000
SITE = "https://www.strava.com"
PAGES = 5  # the first time, or after a long gap: 100 activities
WHEN = ("%b %d, %Y, %I:%M:%S %p", "%d %b %Y, %H:%M:%S", "%b %d, %Y, %H:%M:%S", "%d %b %Y, %I:%M:%S %p", "%Y-%m-%d %H:%M:%S")


def _when(text: str) -> datetime:
    """Strava writes these in UTC."""
    text = " ".join(text.replace("\u202f", " ").split()).replace("Sept ", "Sep ")
    for form in WHEN:
        try:
            return datetime.strptime(text, form).replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    raise ValueError(f"unknown date {text!r}")


def _number(text: str) -> float:
    try:
        return float(text.replace(",", ""))
    except ValueError:
        return 0.0


def parse(data: bytes) -> dict:
    csv.field_size_limit(10_000_000)
    rows = csv.reader(io.StringIO(data.decode("utf-8-sig", errors="replace"), newline=""))
    head = next(rows, [])
    # Some names appear twice. The later one is the exact figure: seconds, and meters whatever units you use.
    at = {name: i for i, name in enumerate(head)}
    if not {"Activity ID", "Activity Date", "Activity Type", "Moving Time"} <= set(at):
        raise ValueError("That isn't Strava's activity list in English. If your Strava is in another language, switch it "
                         "to English, then ask for the archive again.")
    activities, unread = {}, 0
    for row in rows:
        if len(row) <= at["Moving Time"]:
            continue
        cell = lambda name: row[at[name]] if name in at and at[name] < len(row) else ""
        try:
            started = _when(cell("Activity Date")).astimezone()
        except ValueError:
            unread += 1
            continue
        moving = _number(cell("Moving Time"))
        meters = _number(cell("Distance")) if head.count("Distance") > 1 else _number(cell("Average Speed")) * moving
        activities[cell("Activity ID")] = {
            "id": cell("Activity ID"),
            "date": started.date().isoformat(), "type": cell("Activity Type").lower(), "name": cell("Activity Name")[:80],
            "miles": round(meters / 1609.344, 2), "minutes": round(moving / 60, 1),
            "elapsed": round(_number(cell("Elapsed Time")) / 60, 1),
            "avg_hr": round(_number(cell("Average Heart Rate"))) or None,
            "climb_ft": round(_number(cell("Elevation Gain")) * 3.28084)}
    if not activities:
        raise ValueError("I couldn't read any activities in that file." if unread else "That Strava archive has no activities in it.")
    if unread:
        print(f"[strava] {unread} rows had dates I couldn't read")
    return {"activities": sorted(activities.values(), key=lambda a: a["date"]), "skipped": unread}


def from_page(page: dict) -> list[dict]:
    """Activities from one page of your training log."""
    out = []
    for m in page["models"]:
        meters, moving = m.get("distance_raw") or 0, m.get("moving_time_raw") or 0
        # This one counts seconds in the time zone you ran in, so reading it as UTC gives the right day.
        started = datetime.fromtimestamp(m["start_date_local_raw"], timezone.utc)
        out.append({"id": str(m["id"]), "date": started.date().isoformat(), "type": (m.get("sport_type") or m.get("type") or "").lower(),
                    "name": (m.get("name") or "")[:80], "miles": round(meters / 1609.344, 2), "minutes": round(moving / 60, 1),
                    "elapsed": round((m.get("elapsed_time_raw") or moving) / 60, 1), "avg_hr": None,
                    "climb_ft": round((m.get("elevation_gain_raw") or 0) * 3.28084)})
    return out


def merge(old: dict | None, new: list[dict], through: str) -> dict:
    """Put two copies together. Details only one of them has, like heart rate, are kept."""
    known = {a.get("id") or f"{a['date']} {a['miles']}": a for a in (old or {}).get("activities", [])}
    for a in new:
        before = known.get(a["id"], {})
        known[a["id"]] = before | {k: v for k, v in a.items() if v is not None or k not in before}
    return {"activities": sorted(known.values(), key=lambda a: a["date"]), "through": max(through, (old or {}).get("through", ""))}


async def read_site(browser, old: dict | None, pause: float = 2.5) -> dict | None:
    """New activities from the website, added to what's saved. None if signed out."""
    have, new = {a.get("id") for a in (old or {}).get("activities", [])}, []
    for number in range(1, PAGES + 1):
        page = await browser.json(f"{SITE}/athlete/training_activities?page={number}&per_page=20", **{"X-Requested-With": "XMLHttpRequest"})
        if not isinstance(page, dict) or "models" not in page:
            return None
        found = from_page(page)
        new += found
        if len(found) < 20 or any(a["id"] in have for a in found):
            break
        await asyncio.sleep(pause)
    return merge(old, new, datetime.now().date().isoformat())


def load(path: Path) -> dict:
    """An archive ZIP, the folder Safari unpacks it into, or activities.csv itself."""
    if path.is_dir():
        path = path / "activities.csv"
    made = datetime.fromtimestamp(path.stat().st_mtime)
    if path.suffix.lower() == ".zip":
        try:
            with zipfile.ZipFile(path) as z:
                inside = min((i for i in z.infolist() if i.filename.rsplit("/", 1)[-1] == "activities.csv"),
                             key=lambda i: len(i.filename), default=None)
                if not inside or inside.file_size > MAX_BYTES:
                    raise ValueError("That ZIP doesn't have Strava's activity list in it.")
                data, made = z.read(inside), datetime(*inside.date_time)
        except zipfile.BadZipFile:
            raise ValueError("That ZIP didn't finish downloading. Download it again.") from None
    else:
        data = path.read_bytes()
    out = parse(data)
    # What the copy covers: up to when Strava made it, and never before its newest activity or after today.
    out["through"] = min(max(made.date().isoformat(), out["activities"][-1]["date"]), datetime.now().date().isoformat())
    return out


def find(downloads: Path | None = None) -> dict:
    """The newest Strava archive in Downloads."""
    folder = downloads or Path.home() / "Downloads"
    try:
        found = [p for p in folder.iterdir()
                 if (p.suffix.lower() == ".zip" and ("export" in p.name.lower() or "strava" in p.name.lower()))
                 or (p.name.lower().startswith("activities") and p.suffix.lower() == ".csv")
                 or (p.is_dir() and (p / "activities.csv").is_file())]
    except PermissionError:
        raise ValueError("The Mac didn't let me look in Downloads. Open the archive and drop activities.csv onto my window instead.") from None
    except FileNotFoundError:
        found = []
    problem = None
    for path in sorted(found, key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            return load(path)
        except ValueError as e:
            problem = problem or e
    raise problem or ValueError("I don't see it in Downloads yet. Strava emails you a link, often a few hours after you ask. "
                                "Download it, then click this again.")
