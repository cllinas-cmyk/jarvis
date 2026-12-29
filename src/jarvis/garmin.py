"""Reads runs and recovery from Garmin Connect, using a free unofficial library.

Your password is used once to sign in and is never saved. Garmin gives back a token, which is.
"""
from datetime import date, timedelta

from garminconnect import Garmin

from . import config

_pending: tuple | None = None  # (client, state) while Garmin waits for a texted or emailed code


def _tokens() -> str:
    return str(config.folder("garmin"))


def connected() -> bool:
    return any(config.folder("garmin").iterdir())


def login(email: str, password: str) -> bool:
    """Returns True if Garmin also wants a security code."""
    global _pending
    client = Garmin(email, password, return_on_mfa=True)
    status, state = client.login()
    if status == "needs_mfa":
        _pending = (client, state)
        return True
    client.client.dump(_tokens())
    return False


def finish_login(code: str) -> None:
    global _pending
    if not _pending:
        raise ValueError("Start the Garmin sign-in again.")
    client, state = _pending
    client.resume_login(state, code.strip())
    client.client.dump(_tokens())
    _pending = None


def _pace(meters: float, seconds: float) -> str:
    per_mile = round(seconds / (meters / 1609.344))
    return f"{per_mile // 60}:{per_mile % 60:02}/mi"


def summarize(activities: list[dict], today: date) -> dict:
    runs, weeks = [], {}
    for a in activities:
        meters, seconds = a.get("distance") or 0, a.get("duration") or 0
        kind = (a.get("activityType") or {}).get("typeKey", "")
        day = (a.get("startTimeLocal") or "")[:10]
        if not day:
            continue
        run = "running" in kind
        miles = round(meters / 1609.344, 1)
        runs.append({"date": day, "type": kind, "name": a.get("activityName") or "", "miles": miles,
                     "minutes": round(seconds / 60), "avg_hr": a.get("averageHR"),
                     "pace": _pace(meters, seconds) if run and meters > 100 else ""})
        if run:
            monday = date.fromisoformat(day) - timedelta(days=date.fromisoformat(day).weekday())
            weeks[monday.isoformat()] = weeks.get(monday.isoformat(), 0) + meters / 1609.344
    monday = today - timedelta(days=today.weekday())
    return {"activities": runs,
            "weekly_miles": [{"week_of": w, "miles": round(weeks.get(w, 0), 1)}
                             for w in ((monday - timedelta(weeks=n)).isoformat() for n in range(7, -1, -1))],
            "longest_run_miles": max((r["miles"] for r in runs if "running" in r["type"]), default=0)}


def read(today: date | None = None) -> dict:
    today = today or date.today()
    client = Garmin()
    client.login(_tokens())
    client.client.dump(_tokens())  # keep a refreshed token
    data = summarize(client.get_activities_by_date((today - timedelta(weeks=8)).isoformat(), today.isoformat()), today)

    def optional(call, pick):  # not every watch records these
        try:
            return pick(call(today.isoformat()) or {})
        except Exception:
            return None
    sleep = optional(client.get_sleep_data, lambda d: d.get("dailySleepDTO") or {}) or {}
    data["last_night"] = {
        "sleep_hours": round(sleep["sleepTimeSeconds"] / 3600, 1) if sleep.get("sleepTimeSeconds") else None,
        "sleep_score": optional(lambda _: sleep, lambda d: d["sleepScores"]["overall"]["value"]),
        "hrv": optional(client.get_hrv_data, lambda d: d["hrvSummary"]["lastNightAvg"]),
        "hrv_status": optional(client.get_hrv_data, lambda d: d["hrvSummary"]["status"]),
        "readiness": optional(client.get_training_readiness, lambda d: d[0]["score"])}
    data["read_on"] = today.isoformat()
    return data
