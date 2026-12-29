"""Everything Jarvis remembers: schoolwork, exams, shifts, workouts, notes about you."""
from datetime import date, datetime, timedelta
import json
import re
import uuid

from . import coach, config

KINDS = ("assignment", "exam", "shift", "workout", "event")
EXAM = re.compile(r"\b(exam|midterm|final|quiz|test)\b", re.I)
EMPTY = {"items": [], "canvas": [], "canvas_done": [], "canvas_url": "", "calendar": [],
         "memory": [], "training_profile": "", "garmin": None, "whoop": None, "program": None, "strava": None, "strava_site": None, "checkins": [], "reviewed": "",
         "athlete": None, "suggestion": None, "turned_down": [], "coach_seen": {}, "hidden": [], "plan_files": [], "pace": 15, "calendar_off": ["Training"],
         "sites": [], "canvas_site": "", "syllabi": {}, "syllabi_seen": [], "mail": False, "texts": False, "setup_hidden": False}


def parse(value: str) -> datetime:
    """'2027-02-03' or '2027-02-03T14:00' -> local time without a zone."""
    when = datetime.fromisoformat(value)
    return when.astimezone().replace(tzinfo=None) if when.tzinfo else when


def is_day(value: str) -> bool:
    return len(value) == 10


def normalize(value: str) -> str:
    return date.fromisoformat(value).isoformat() if is_day(value) else parse(value).isoformat(timespec="minutes")


def clean_item(raw: dict) -> dict:
    """Check an item Claude proposed. Raises ValueError with a message Claude can act on."""
    kind, title = raw.get("kind"), str(raw.get("title", "")).strip()
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}")
    if not title:
        raise ValueError("every item needs a title")
    start = normalize(raw["start"])
    end = raw.get("end") or ""
    if end:
        end = normalize(end)
        if is_day(end) != is_day(start):
            raise ValueError(f"{title}: start and end must both be dates or both be date-times")
        if parse(end) <= parse(start):
            raise ValueError(f"{title}: end must be after start")
    item = {"kind": kind, "title": title, "course": str(raw.get("course") or ""), "start": start,
            "end": end, "notes": str(raw.get("notes") or "")}
    if kind == "workout":
        item["miles"] = round(float(raw.get("miles") or 0), 1)
    return item


def same(a: dict, b: dict) -> bool:
    key = lambda i: (i["title"].casefold().strip(), i["start"])
    return key(a) == key(b)


class Store:
    def __init__(self, path=None):
        self.path = path or config.folder() / "state.json"
        self.data = json.loads(json.dumps(EMPTY))
        if self.path.exists():
            self.data |= json.loads(self.path.read_text())

    def save(self) -> None:
        config.write_private(self.path, json.dumps(self.data, indent=1))

    def add(self, items: list[dict]) -> list[dict]:
        added = []
        for item in items:
            if not any(i["kind"] == item["kind"] and same(i, item) for i in self.data["items"]):
                item = item | {"id": uuid.uuid4().hex[:8], "done": False}
                self.data["items"].append(item)
                added.append(item)
        self.save()
        return added

    def find(self, item_id: str) -> dict:
        for item in self.all_items():
            if item["id"] == item_id:
                return item
        raise ValueError(f"no item with id {item_id}")

    def remove(self, item_id: str) -> None:
        self.data["items"] = [i for i in self.data["items"] if i["id"] != item_id]
        self.save()

    def set_done(self, item_id: str, done: bool) -> None:
        self.find(item_id)
        if item_id.startswith("canvas:"):
            finished = set(self.data["canvas_done"]) - {item_id}
            self.data["canvas_done"] = sorted(finished | ({item_id} if done else set()))
        for item in self.data["items"]:
            if item["id"] == item_id:
                item["done"] = done
        self.save()

    def all_items(self) -> list[dict]:
        done = set(self.data["canvas_done"])
        return self.data["items"] + [i | {"done": i["id"] in done} for i in self.data["canvas"]]

    def merged(self) -> list[dict]:
        """Jarvis's own dates and Google Calendar's. The same exam can be in both, so it's shown once."""
        own = [i for i in self.data["items"] if i["kind"] != "assignment"]
        return own + [e | {"kind": "calendar"} for e in self.data["calendar"] if not any(same(e, i) for i in own)]

    def dashboard(self, now: datetime | None = None, days: int = 7) -> dict:
        """What the screen shows and what Claude sees when it asks how things stand."""
        now = now or datetime.now()
        today = now.date()
        items = sorted(self.all_items(), key=lambda i: parse(i["start"]))
        until = lambda i: (parse(i["start"]).date() - today).days

        merged = self.merged()

        def on_day(e, day):
            start = parse(e["start"])
            end = parse(e["end"]) if e.get("end") else start + timedelta(minutes=1)
            midnight = datetime.combine(day, datetime.min.time())
            return start < midnight + timedelta(days=1) and end > midnight
        week = [{"date": d.isoformat(),
                 "events": sorted((e for e in merged if on_day(e, d)), key=lambda e: parse(e["start"]))}
                for d in (today + timedelta(days=n) for n in range(days))]

        exams = [i | {"days": until(i)} for i in sorted(merged, key=lambda e: parse(e["start"]))
                 if until(i) >= 0 and (i["kind"] == "exam" or (i["kind"] != "workout" and EXAM.search(i["title"])))]
        due = [i | {"days": until(i)} for i in items
               if i["kind"] == "assignment" and -14 <= until(i) <= 21 and not (i["done"] and until(i) < 0)]
        workouts = [i for i in items if i["kind"] == "workout" and -1 <= until(i) <= 7]
        return {"now": now.isoformat(timespec="minutes"), "week": week, "due": due, "exams": exams[:12],
                "workouts": workouts, "garmin": self.data["garmin"], "memory": self.data["memory"],
                "training_profile": self.data["training_profile"], "program": self.data["program"],
                "coach": coach.report(self.data, today)}
