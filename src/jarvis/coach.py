"""The coaching maths: what you planned, what you did, how recovered you are, and whether a plan is sane.

This is plain arithmetic so it's the same every day. Claude explains it and suggests changes; you approve them.
"""
from datetime import date, timedelta
import re

MARATHON = 26.2188
RACES = {"5K": (3.05, 3.35), "10K": (6.1, 6.6), "half marathon": (13.0, 13.6), "marathon": (26.1, 27.2)}


def runs(data: dict) -> list[dict]:
    """Every run from every source, oldest first. When two recorded the same day, Garmin wins, then Strava."""
    days: dict[str, list] = {}
    for source in ("whoop", "strava", "garmin"):
        mine: dict[str, list] = {}
        for a in (data.get(source) or {}).get("activities", []):
            if "run" in a["type"] and a["miles"]:
                mine.setdefault(a["date"], []).append(a)
        days |= mine
    live, through = _live(data), (data.get("strava") or {}).get("through", "")
    if not live:  # nothing is watching, so trust what you ticked off or told Jarvis
        told = {c["date"]: c["miles"] for c in data.get("checkins", []) if c.get("miles")}
        ticked = {i["start"][:10]: i["miles"] for i in data["items"] if i["kind"] == "workout" and i["done"] and i.get("miles")}
        for day, miles in (ticked | told).items():
            if day > through and day not in days:
                days[day] = [{"date": day, "type": "run", "name": "", "miles": miles}]
    return [r for day in sorted(days) for r in days[day]]


def _live(data: dict) -> bool:
    return bool(data.get("garmin") or data.get("whoop"))


def runs_by_day(data: dict) -> dict[str, float]:
    days: dict[str, float] = {}
    for r in runs(data):
        days[r["date"]] = days.get(r["date"], 0) + r["miles"]
    return days


def mark_done(data: dict) -> bool:
    """Tick off planned runs the watch saw. Returns True if anything changed."""
    ran, changed = runs_by_day(data), False
    for i in data["items"]:
        if i["kind"] == "workout" and i.get("miles") and not i["done"] and ran.get(i["start"][:10], 0) >= 0.7 * i["miles"]:
            i["done"] = changed = True
    return changed


# --- what your history says

def clock(minutes: float) -> str:
    seconds = round(minutes * 60)
    hours, rest = divmod(seconds, 3600)
    return f"{hours}:{rest // 60:02}:{rest % 60:02}" if hours else f"{rest // 60}:{rest % 60:02}"


def pace(run: dict) -> str:
    return clock(run["minutes"] / run["miles"]) if run.get("minutes") and run["miles"] else ""


def brief(run: dict) -> dict:
    keep = {k: run[k] for k in ("date", "name", "miles", "avg_hr", "climb_ft") if run.get(k)}
    return keep | {"pace": pace(run)} if pace(run) else keep


def _sane(run: dict) -> bool:
    """Leaves out bike rides saved as runs and forgotten watches."""
    return bool(run.get("minutes")) and 5 <= run["minutes"] / run["miles"] <= 20


def fitness(ran: list[dict], today: date) -> dict | None:
    """Marathon estimate and training paces, from the best run of the last six months.

    Uses Riegel's race formula. Its usual exponent, 1.06, flatters people who run fewer miles, so the slow end uses 1.15.
    """
    since = (today - timedelta(days=182)).isoformat()
    took = lambda r: r.get("elapsed") or r["minutes"]
    best = min((r for r in ran if r["date"] >= since and r["miles"] >= 3 and _sane(r)),
               key=lambda r: took(r) * (MARATHON / r["miles"]) ** 1.06, default=None)
    if not best:
        return None
    guess = lambda power: took(best) * (MARATHON / best["miles"]) ** power
    longer = best["miles"] >= MARATHON
    hour = 60 / (best["miles"] * (60 / took(best)) ** (1 / 1.06))  # minutes a mile you could race for one hour
    return {"based_on": brief(best), "marathon_estimate": [clock(guess(1.06)), clock(guess(1.06 if longer else 1.15))],
            "_minutes": [guess(1.06), guess(1.06 if longer else 1.15)],
            "paces_per_mile": {"easy": f"{clock(hour * 1.17)} to {clock(hour * 1.3)}", "tempo": clock(hour),
                               "marathon_now": f"{clock(guess(1.06) / MARATHON)} to {clock(guess(1.15) / MARATHON)}"},
            "caution": "Only as good as that run. If it wasn't a hard effort, real fitness is better than this."}


def history(ran: list[dict], today: date) -> dict | None:
    """The things a coach would ask on day one."""
    if not ran:
        return None
    day = lambda r: date.fromisoformat(r["date"])
    weeks: dict[date, float] = {}
    years: dict[str, list] = {}
    for r in ran:
        monday = day(r) - timedelta(days=day(r).weekday())
        weeks[monday] = weeks.get(monday, 0) + r["miles"]
        years.setdefault(r["date"][:4], []).append(r["miles"])
    peak = max(weeks, key=weeks.get)
    this = today - timedelta(days=today.weekday())
    twelve = [r for r in ran if this - timedelta(weeks=12) <= day(r) < this]
    longest = max(ran, key=lambda r: r["miles"])

    bests = {}
    for name, (low, high) in RACES.items():
        tries = [r for r in ran if low <= r["miles"] <= high and _sane(r)]
        if tries:
            top = min(tries, key=lambda r: r.get("elapsed") or r["minutes"])
            bests[name] = {"time": clock(top.get("elapsed") or top["minutes"]), "date": top["date"], "name": top.get("name", "")}

    # Breaks of two weeks or more, and whether the miles jumped right before them
    breaks, days = [], sorted({day(r) for r in ran if day(r) > today - timedelta(days=1096)})
    miles = lambda first, last: sum(r["miles"] for r in ran if first <= day(r) <= last)
    for a, b in zip(days, days[1:]):
        if (b - a).days > 14:
            week, before = miles(a - timedelta(days=6), a), miles(a - timedelta(days=34), a - timedelta(days=7)) / 4
            breaks.append({"stopped": a.isoformat(), "days_off": (b - a).days - 1, "last_week_miles": round(week, 1),
                           "usual_before": round(before, 1), "miles_had_jumped": bool(before >= 5 and week > before * 1.3)})

    # Speed for each heartbeat. More of it at the same effort means fitter.
    def beats(first, last):
        values = sorted(r["miles"] * 1609 / (r["minutes"] * r["avg_hr"]) for r in ran
                        if first <= day(r) < last and r["miles"] >= 3 and r.get("avg_hr") and _sane(r))
        return values[len(values) // 2] if len(values) >= 5 else None
    now, then = beats(today - timedelta(days=42), today + timedelta(days=1)), beats(today - timedelta(days=126), today - timedelta(days=42))
    return {"runs": len(ran), "since": ran[0]["date"], "miles": round(sum(r["miles"] for r in ran)),
            "by_year": {y: {"runs": len(m), "miles": round(sum(m))} for y, m in years.items()},
            "longest_ever": brief(longest), "longest_last_12_weeks": max((r["miles"] for r in twelve), default=0),
            "biggest_week": {"week_of": peak.isoformat(), "miles": round(weeks[peak], 1)},
            "runs_a_week_lately": round(len(twelve) / 12, 1), "best_times": bests, "breaks": breaks[-5:],
            "heart_rate_trend": f"{abs(now / then - 1):.0%} {'more' if now >= then else 'less'} speed per heartbeat than the three months before" if now and then else None,
            "last_run": brief(ran[-1])}


def load(data: dict, today: date) -> list[dict]:
    """Fitness, fatigue and form for the last 60 days, the way training software does it.

    Each workout gets a score from its minutes and heart rate (Banister's formula). Fitness is the 42 day average of those,
    fatigue the 7 day average, and form is the gap. When two sources saw a day, the bigger total counts.
    """
    band = data.get("whoop") or {}
    rest = min((d["resting_hr"] for d in band.get("days", []) if d.get("resting_hr")), default=55)
    everything = {s: (data.get(s) or {}).get("activities", []) for s in ("garmin", "strava", "whoop")}
    top = max([195, *(a["max_hr"] for a in everything["whoop"] if a.get("max_hr"))])
    days: dict[str, float] = {}
    for activities in everything.values():
        mine: dict[str, float] = {}
        for a in activities:
            minutes = min(a.get("minutes") or a.get("length") or 0, 600)
            effort = min(max(((a.get("avg_hr") or 0) - rest) / (top - rest), 0), 1) or 0.6
            mine[a["date"]] = mine.get(a["date"], 0) + minutes * effort * 0.64 * 2.718 ** (1.92 * effort)
        for day, score in mine.items():
            days[day] = max(days.get(day, 0), score)
    since = min((d for d in days if d >= (today - timedelta(days=240)).isoformat()), default=None)
    if not since or (today - (day := date.fromisoformat(since))).days < 14:
        return []
    first = sum(s for d, s in days.items() if since <= d < (day + timedelta(days=14)).isoformat()) / 14  # don't start from zero
    fit = tired = first
    out = []
    while day <= today:
        score = days.get(day.isoformat(), 0)
        out.append({"date": day.isoformat(), "fitness": round(fit), "fatigue": round(tired), "form": round(fit - tired)})
        fit, tired = fit + (score - fit) / 42, tired + (score - tired) / 7
        day += timedelta(days=1)
    return out[-60:]


def report(data: dict, today: date) -> dict:
    ran, daily = runs(data), runs_by_day(data)
    watch, band, archive = data.get("garmin") or {}, data.get("whoop") or {}, data.get("strava") or {}
    checkins = sorted(data.get("checkins", []), key=lambda c: c["date"])
    # With only an old Strava copy, days after it are unknown, not days off. Measure "usual" up to where it ends.
    known = today
    if archive and not _live(data):
        known = min(today, date.fromisoformat(max([archive["through"], *daily])))
    current = (today - known).days <= 7
    total = lambda first, last: round(sum(m for d, m in daily.items() if first <= date.fromisoformat(d) <= last), 1)
    week = total(today - timedelta(days=6), today)
    usual = round(total(known - timedelta(days=34), known - timedelta(days=7)) / 4, 1)
    fresh = lambda source: source.get("read_on") == today.isoformat()
    night = watch.get("last_night") or {} if fresh(watch) else {}
    band_now = band if fresh(band) else {}
    recovery = (band_now.get("recovery") or {}).get("recovery")
    sleep = band_now.get("sleep_hours") or night.get("sleep_hours")
    readiness = night.get("readiness")

    workouts = sorted((i for i in data["items"] if i["kind"] == "workout"), key=lambda i: i["start"])
    day = lambda i: date.fromisoformat(i["start"][:10])
    missed = [i for i in workouts if not i["done"] and today - timedelta(days=7) <= day(i) < today]
    todays = [i for i in workouts if day(i) == today and not i["done"]]

    flags = []
    lately = [c for c in checkins if date.fromisoformat(c["date"]) > today - timedelta(days=8)]
    if lately and lately[-1].get("pain"):
        flags.append(f"You told me about pain: {lately[-1]['pain']}. No hard running until it settles. If it lasts or gets worse, see someone.")
    if len(lately) >= 3 and all(c["effort"] >= 8 for c in lately[-3:]):
        flags.append("Your last three runs all felt hard. Most should feel easy.")
    tired = [w for w in (f"WHOOP recovery is {round(recovery)}%" if recovery is not None and recovery < 34 else "",
                         f"Garmin readiness is {readiness}" if readiness is not None and readiness < 30 else "",
                         f"you slept {sleep} hours" if sleep and sleep < 6 else "") if w]
    if tired:
        flags.append("Take it easier today: " + " and ".join(tired) + ".")
    if current and usual >= 5 and week > usual * 1.3:
        flags.append(f"You ran {week} miles in the last 7 days. You usually run about {usual}. Hold steady before adding more.")
    if len(missed) > 1 or any((i.get("miles") or 0) >= 8 for i in missed):
        flags.append("Missed in the last week: " + ", ".join(i["title"] for i in missed) + ". Don't cram them in.")
    program, shape = data.get("program"), fitness(ran, today)
    monday = today - timedelta(days=today.weekday())
    out = {"last_7_days_miles": week if current else None, "usual_weekly_miles": usual, "recovery": recovery, "readiness": readiness,
           "sleep_hours": sleep, "usual_hrv": band.get("usual_hrv"), "strain": (band_now.get("recovery") or {}).get("strain"),
           "resting_hr": (band_now.get("recovery") or {}).get("resting_hr"), "sleep_score": band_now.get("sleep_score") or night.get("sleep_score"), "hrv": (band_now.get("recovery") or {}).get("hrv") or night.get("hrv"),
           "missed": missed, "today": todays, "flags": flags, "has_data": bool(ran or watch or band),
           "data_ends": None if current else known.isoformat(), "history": history(ran, today), "fitness": None,
           "weekly_miles": [{"week_of": (w := monday - timedelta(weeks=n)).isoformat(), "miles": total(w, w + timedelta(days=6))}
                            for n in range(11, -1, -1)]}
    if shape:
        out["fitness"] = {k: v for k, v in shape.items() if not k.startswith("_")}
    last = next((r for r in reversed(ran) if r.get("minutes")), None)
    if last and today - timedelta(days=2) <= date.fromisoformat(last["date"]) <= today and not any(c["date"] == last["date"] for c in checkins):
        out["ask_about"] = brief(last)
    if program:
        out["days_to_race"] = (date.fromisoformat(program["race_date"]) - today).days
        out["this_week"] = next((w for w in program["weeks"] if w["week_of"] == monday.isoformat()), None)
        if goal := program.get("goal_minutes"):
            miles = program.get("race_miles") or MARATHON
            out["goal_pace"] = clock(goal / miles)
            if shape and abs(miles - MARATHON) < 1:
                fast, slow = shape["_minutes"]
                out["goal_check"] = ("already within reach" if goal >= slow else "a stretch, but in range" if goal >= fast else
                                     f"{round((1 - goal / fast) * 100)}% faster than the quick end of the current estimate")
    return out


def check_dates(race_date: str, weeks: list[dict], today: date) -> list[str]:
    """What has to be right for any plan to work, theirs or ours."""
    race = date.fromisoformat(race_date)
    if race <= today:
        return ["the race date has passed"]
    starts = [date.fromisoformat(w["week_of"]) for w in weeks]
    if not starts or any(s.weekday() for s in starts) or any(b - a != timedelta(days=7) for a, b in zip(starts, starts[1:])):
        return ["weeks must be consecutive and each week_of must be a Monday"]
    if not starts[-1] <= race <= starts[-1] + timedelta(days=6):
        return ["the last week must be the one with the race in it"]
    return []


def check_program(race_date: str, weeks: list[dict], usual: float | None, today: date) -> list[str]:
    """Problems with a marathon build-up, in words Claude can fix. Empty means it passes."""
    if problems := check_dates(race_date, weeks, today):
        return problems
    if date.fromisoformat(weeks[0]["week_of"]) > today + timedelta(days=13):
        problems.append("the first week must start within the next two weeks")
    miles = [w["miles"] for w in weeks]
    if usual is not None and miles[0] > max(usual * 1.15 + 2, 8):
        problems.append(f"week 1 has {miles[0]} miles but they usually run {usual}")
    climb = 0
    for n in range(1, len(miles)):
        peak = max(miles[:n])
        if miles[n] > peak * 1.12 + 1:
            problems.append(f"week {n + 1} jumps to {miles[n]} miles from a best of {peak}")
        climb = climb + 1 if miles[n] > miles[n - 1] * 0.9 else 0
        if climb == 4:
            problems.append(f"weeks {n - 3} to {n + 1} need an easier week among them")
    for n, w in enumerate(weeks):
        if w["long_run"] > 22:
            problems.append(f"week {n + 1}'s long run is over 22 miles")
        if w["long_run"] > max(w["miles"] * 0.6, 4):
            problems.append(f"week {n + 1}'s long run is more than 60% of its miles")
    if len(miles) >= 6 and (miles[-1] > max(miles) * 0.5 or miles[-2] > max(miles) * 0.8):
        problems.append("it needs a taper: the week before race week at most 80% of the biggest week, race week at most 50%, not counting the race")
    return problems


KINDS_OF_RUN = (  # first match wins
    ("race", r"race day|time trial"), ("strength", r"strength|weights|lift|gym|core\b"), ("cross", r"cross|bike|cycl|swim|yoga|elliptical|walk\b"),
    ("intervals", r"\d+\s*[x×]|interval|repeat|fartlek|hill|track|speed|strides"), ("tempo", r"tempo|threshold|steady"),
    ("pace", r"\bpace\b|\bmp\b|race pace"), ("long", r"long"), ("easy", r"easy|recovery|run|jog|shake|\bmi"))


def details(title: str, miles: float | None, notes: str, paces: dict | None, goal_pace: str | None) -> dict:
    """What a workout looks like step by step. Fills in what the plan leaves out, from the runner's own paces."""
    kind = next((k for k, words in KINDS_OF_RUN if re.search(words, title, re.I)), "")
    paces, miles = paces or {}, miles or 0
    if kind == "long" and 0 < miles < 6:
        kind = "easy"
    easy = f"{paces['easy']} a mile" if paces.get("easy") else "slow enough to talk in full sentences"
    tempo = f"{paces['tempo']} a mile" if paces.get("tempo") else "comfortably hard, a few words at a time"
    goal = f"{goal_pace} a mile" if goal_pace else "the pace you want to hold on race day"
    ends = 1 if miles >= 4 else 0.5  # easy miles before and after the hard part
    hard = round(max(miles - 2 * ends, 0), 1)
    warm, cool = ["Warm-up", f"{ends:g} mile easy, {easy}"], ["Cool-down", f"{ends:g} mile easy, then stretch your calves and hips"]
    steps, effort, why, target = {
        "easy": ([["Whole run", f"{miles:g} miles at {easy}" if miles else f"Easy, {easy}"]], "2 to 4 out of 10",
                 "Builds your base without wearing you out. Going slower than feels natural is the point.", paces.get("easy")),
        "long": ([["Start", "First 2 miles extra slow"], ["Main part", f"The rest at {easy}"],
                  ["Fuel", "Water as you need it, and something to eat every 40 minutes or so" if miles >= 10 else "Water if it's warm"]], "3 to 5 out of 10",
                 "Teaches your legs and your stomach to keep going. Finishing matters, speed doesn't.", paces.get("easy")),
        "tempo": ([warm, ["Main part", f"{hard:g} miles at {tempo}" if hard else tempo], cool], "6 to 7 out of 10",
                  "Raises the speed you can hold for a long time.", paces.get("tempo")),
        "pace": ([warm, ["Main part", f"{hard:g} miles at {goal}" if hard else goal], cool], "5 to 6 out of 10",
                 "Gets race pace into your legs, so it feels normal on the day.", goal_pace),
        "intervals": ([warm, ["Main part", f"{title}. Hard but in control, with an easy jog between each one"], cool], "7 to 8 out of 10",
                      "Makes your normal paces feel easier. Stop early if your form falls apart.", None),
        "strength": ([["Warm-up", "5 minutes of easy movement"], ["Main part", "2 to 3 rounds: 10 squats, 10 lunges a side, 15 calf raises, 12 bridges, 30 second plank"],
                      ["Finish", "Stop with a couple of reps left in you"]], "4 to 5 out of 10", "Strong legs and hips keep you from getting hurt.", None),
        "cross": ([["Main part", "Easy and steady. You should be able to talk"]], "2 to 4 out of 10", "Keeps you fit while your legs get a break from pounding.", None),
        "race": ([["Start", "Hold back for the first few miles, even if it feels too easy"], ["Middle", f"Settle in at {goal}"], ["Finish", "Give what's left"]],
                 "All of it", "This is what it was all for.", goal_pace)}.get(kind, ([], "", "", None))
    if "\n" in notes or re.search(r"warm.?up|cool.?down", notes, re.I):
        steps = []  # the plan already spells it out
    out = {"steps": steps, "effort": effort, "why": why, "pace": target or "", "time": ""}
    ends_of = [int(m) * 60 + int(s) for m, s in re.findall(r"(\d+):(\d\d)", paces.get("easy") or "")]
    if miles and ends_of and kind not in ("strength", "cross"):
        at = [int(m) * 60 + int(s) for m, s in re.findall(r"(\d+):(\d\d)", target or "")] or ends_of
        mixed = kind in ("tempo", "pace", "intervals")
        total = hard * sum(at) / len(at) + 2 * ends * sum(ends_of) / len(ends_of) if mixed else miles * sum(at) / len(at)
        minutes = round(total / 60 / 5) * 5
        out["time"] = f"{minutes // 60} h {minutes % 60} min" if minutes >= 60 else f"{minutes} min"
    return out
