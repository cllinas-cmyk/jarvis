"""Reads the private calendar link that Canvas gives every student. It can't change anything in Canvas."""
from datetime import date, datetime, timedelta
from urllib.parse import urlsplit
import re

import aiohttp
import icalendar
import recurring_ical_events

from .store import EXAM

LIMIT = 10_000_000


def check_url(url: str) -> str:
    url = re.sub(r"^webcal://", "https://", url.strip())
    parts = urlsplit(url)
    if parts.scheme != "https" or "/feeds/calendars/" not in parts.path:
        raise ValueError("That isn't a Canvas calendar feed link. In Canvas, open Calendar, then click Calendar Feed.")
    return url


async def fetch(url: str) -> list[dict]:
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30), trust_env=True) as http:
        async with http.get(url) as response:
            if response.status != 200:
                raise ValueError(f"Canvas answered with error {response.status}. The link may have changed.")
            body = await response.content.read(LIMIT)
    return read(body)


def _local(value: date | datetime) -> str:
    if isinstance(value, datetime):
        value = value.astimezone() if value.tzinfo else value
        return value.replace(tzinfo=None).isoformat(timespec="minutes")
    return value.isoformat()


def read(ics: bytes, today: date | None = None) -> list[dict]:
    today = today or date.today()
    found = recurring_ical_events.of(icalendar.Calendar.from_ical(ics)).between(
        today - timedelta(days=30), today + timedelta(days=200))
    items = []
    for event in found:
        uid, start = str(event.get("UID", "")), _local(event["DTSTART"].dt)
        title, course = str(event.get("SUMMARY", "Untitled")).strip(), ""
        if m := re.fullmatch(r"(.*\S)\s*\[([^\[\]]+)\]", title, re.S):  # Canvas writes "Essay 1 [ENGL110]"
            title, course = m[1], m[2]
        assignment = "assignment" in uid
        end = _local(event["DTEND"].dt) if "DTEND" in event and not assignment else ""
        url = str(event.get("URL", ""))
        items.append({
            "id": f"canvas:{uid}:{start}" if "RRULE" in event or "RECURRENCE-ID" in event else f"canvas:{uid}",
            "kind": "assignment" if assignment else "exam" if EXAM.search(title) else "event",
            "title": title, "course": course, "start": start, "end": end if end > start else "", "notes": "",
            "url": url if url.startswith("https://") else ""})
    return items
