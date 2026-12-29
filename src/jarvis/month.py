"""The monthly calendar: everything on each day, with what training that day should include."""
from collections import Counter
from datetime import date, datetime, timedelta

from . import coach
from .store import is_day, parse, same

BEFORE = 28  # days kept from before this month's page, so the week view can look back
AHEAD = 84  # days shown past the start of this month's page, or through race month if that's later


def first_day(today: date) -> date:
    """The Sunday that starts this month's page."""
    first = today.replace(day=1)
    return first - timedelta(days=(first.weekday() + 1) % 7)


def _split(miles: float, days: int) -> list[float]:
    """Share miles over some days in half-mile steps, adding up to the same total."""
    each = int(miles / days * 2) / 2
    out = [each] * days
    extra = round(miles - each * days, 1)
    for n in range(days):
        step = min(extra, 0.5)
        out[n], extra = round(out[n] + step, 1), round(extra - step, 1)
    return [m for m in out if m > 0]


def _long_day(data: dict, today: date) -> int:
    """The weekday they picked or usually run long. Sunday if there's nothing to go on."""
    if data.get("athlete"):
        return data["athlete"]["long_day"]
    best: dict[date, tuple] = {}
    for r in coach.runs(data):
        day = date.fromisoformat(r["date"])
        if day > today - timedelta(weeks=12):
            monday = day - timedelta(days=day.weekday())
            best[monday] = max(best.get(monday, (0, 0)), (r["miles"], day.weekday()))
    if len(best) < 4:
        return 6
    return Counter(d for _, d in best.values()).most_common(1)[0][0]


def draft(data: dict, today: date, paces: dict | None) -> dict[str, dict]:
    """A simple day-by-day version of the plan, for weeks the coach hasn't filled in yet."""
    program = data.get("program")
    if not program:
        return {}
    planned = {date.fromisoformat(i["start"][:10]) for i in data["items"] if i["kind"] == "workout"}
    race, long_day, out = date.fromisoformat(program["race_date"]), _long_day(data, today), {}
    easy = f"Easy, {paces['easy']} a mile." if paces else "Easy. You should be able to talk."

    def put(day: date, title: str, notes: str, miles: float | None = None) -> None:
        if day >= today and day not in planned:
            out[day.isoformat()] = {"kind": "workout", "title": title, "start": day.isoformat(), "miles": miles, "notes": notes, "draft": True}
    for week in program["weeks"]:
        monday = date.fromisoformat(week["week_of"])
        days = [monday + timedelta(days=n) for n in range(7)]
        if race not in days and planned & set(days):
            continue  # the coach has done this one
        if race in days:
            before = [race - timedelta(days=n) for n in (5, 3, 2) if race - timedelta(days=n) >= monday]
            if not planned & set(days):
                for day in days:
                    put(day, "Rest", "Race week. Sleep, eat well and stay off your feet.")
                for day, miles in zip(before, _split(week["miles"], len(before)) if before else []):
                    put(day, f"Easy run {miles:g} mi", f"{easy} Keep it short and loose.", miles)
            put(race, f"Race day: {program['race']}", f"Goal: {program['goal']}", program.get("race_miles"))
            continue
        long, others = week["long_run"], max(week["miles"] - week["long_run"], 0)
        runs = 2 if week["miles"] < 15 else 3 if week["miles"] < 28 else 4 if week["miles"] < 42 else 5
        while runs < 5 and others / runs > max(long, 3):
            runs += 1
        free = (data.get("athlete") or {}).get("days") or range(7)
        far = [days[(long_day - n) % 7] for n in (5, 3, 4, 2, 1, 6) if (long_day - n) % 7 in free]
        runs = min(runs, len(far))
        for day in days:
            put(day, "Rest", "A day off is part of the plan. A walk or stretching is fine.")
        if runs < 4:  # on a day with no run
            put(next(days[(long_day - n) % 7] for n in (2, 4, 6, 1, 3, 5) if days[(long_day - n) % 7] not in far[:runs]), "Strength, 20 to 30 min", "Squats, lunges, calf raises, bridges and planks. Stop before you're worn out.")
        for day, miles in zip(far, _split(others, runs) if runs else []):
            put(day, f"Easy run {miles:g} mi", easy, miles)
        put(days[long_day], f"Long run {long:g} mi", easy + (" Practice eating and drinking like race day." if long >= 10 else ""), long)
    return out


def _grade(plan: list[dict], planned: float, ran: float, day: str, today: date) -> str:
    """Green, yellow or red, for how a day went against the plan."""
    if not plan or day > today.isoformat():
        return ""
    if all(e.get("done") for e in plan) or planned and ran >= planned * 0.7:
        return "over" if planned and ran > planned * 1.3 + 0.5 else "good"
    if ran or any(e.get("done") for e in plan):
        return "short"
    return "missed" if day < today.isoformat() else ""


def days(store, today: date, report: dict) -> list[dict]:
    data, first = store.data, first_day(today)
    last = first + timedelta(days=AHEAD - 1)
    if data["program"]:
        race = date.fromisoformat(data["program"]["race_date"])
        last = max(last, min(race + timedelta(days=37), first + timedelta(days=300)))
    pages = {(first + timedelta(days=n)).isoformat(): {"events": [], "did": []} for n in range(-BEFORE, (last - first).days + 1)}

    def put(day: str, kind: str, thing: dict) -> None:
        if day in pages:
            pages[day][kind].append(thing)
    for e in store.merged():
        start = parse(e["start"])
        end = parse(e["end"]) if e.get("end") else start
        day, until = start.date(), (end - timedelta(minutes=1)).date() if end > start else start.date()
        while day <= until and day <= last:
            put(day.isoformat(), "events", e if day == start.date() else e | {"start": day.isoformat()})
            day += timedelta(days=1)
    for a in store.all_items():
        if a["kind"] == "assignment":
            put(a["start"][:10], "events", a)
    for day, plan in draft(data, today, (report.get("fitness") or {}).get("paces_per_mile")).items():
        put(day, "events", dict(plan))
    for r in coach.runs(data):
        put(r["date"], "did", {"title": f"Ran {round(r['miles'], 1):g} mi", "notes": ", ".join(filter(None, (
            f"{coach.pace(r)} a mile" if coach.pace(r) else "", f"heart rate {r['avg_hr']}" if r.get("avg_hr") else "")))})
    band = data["whoop"] or {}
    for a in band.get("activities", []):
        if "run" not in a["type"]:
            put(a["date"], "did", {"title": a["type"].capitalize(), "notes": f"{a.get('length') or '?'} min, strain {a['strain']}"})
    for d in band.get("days", []):
        if d["date"] in pages:
            pages[d["date"]]["recovery"] = d["recovery"]
    race = (data["program"] or {}).get("race_date")
    ran = coach.runs_by_day(data)
    for day, p in pages.items():
        plan = [e for e in p["events"] if e["kind"] == "workout" and e["title"] != "Rest"]
        p["planned"], p["ran"] = round(sum(e.get("miles") or 0 for e in plan), 1), round(ran.get(day, 0), 1)
        p["grade"] = _grade(plan, p["planned"], p["ran"], day, today) if day != race else ""
        for e in plan:
            e["detail"] = coach.details(e["title"], e.get("miles"), e.get("notes") or "", (report.get("fitness") or {}).get("paces_per_mile"), report.get("goal_pace"))
    order = lambda e: (not is_day(e["start"]), e["start"])
    return [{"date": day, **p, "events": sorted(p["events"], key=order)} for day, p in pages.items()]
