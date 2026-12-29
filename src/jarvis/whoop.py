"""Reads WHOOP through its free official developer access, using an app you register in your own WHOOP account."""
from datetime import datetime, timedelta, timezone
import json
import re
import secrets
import time
from urllib.parse import parse_qs, urlencode, urlsplit

import requests

from . import config

SITE = "https://api.prod.whoop.com"
REDIRECT = "https://localhost/whoop"  # nothing is there: the user copies the address WHOOP sends them to
SCOPES = "offline read:recovery read:sleep read:workout read:cycles"
_state = ""


def _path():
    return config.folder() / "whoop.json"


def _load() -> dict:
    return json.loads(_path().read_text()) if _path().exists() else {}


def connected() -> bool:
    return "refresh_token" in _load()


def waiting() -> bool:
    """Whether the user is off saying yes at WHOOP."""
    return bool(_state)


def begin(client_id: str, client_secret: str) -> str:
    """Save the app's details and return the WHOOP page where the user says yes."""
    global _state
    _state = secrets.token_hex(8)
    config.write_private(_path(), json.dumps({"id": client_id.strip(), "secret": client_secret.strip()}))
    return f"{SITE}/oauth/oauth2/auth?" + urlencode({"client_id": client_id.strip(), "redirect_uri": REDIRECT,
                                                     "response_type": "code", "scope": SCOPES, "state": _state})


def _token(saved: dict, **form) -> dict:
    response = requests.post(f"{SITE}/oauth/oauth2/token", timeout=20,
                             data={"client_id": saved["id"], "client_secret": saved["secret"], **form})
    response.raise_for_status()
    new = response.json()
    saved |= {"access_token": new["access_token"], "refresh_token": new.get("refresh_token") or saved.get("refresh_token"),
              "expires": time.time() + new.get("expires_in", 3600) - 120}
    config.write_private(_path(), json.dumps(saved))
    return saved


def finish(address: str) -> None:
    """`address` is where WHOOP sent the browser after the user said yes."""
    global _state
    answer = parse_qs(urlsplit(address.strip()).query)
    if problem := answer.get("error", [""])[0]:
        raise ValueError({"access_denied": "WHOOP says you didn't allow it. Try again and click Grant.",
                          "invalid_scope": "WHOOP says a box isn't ticked. Edit your WHOOP app, tick every read scope, save, and try again."}
                         .get(problem, f"WHOOP said no: {re.sub(r'[^a-z_ ]', '', problem)[:40]}."))
    if "code" not in answer:
        raise ValueError("That isn't the right address. It starts with https://localhost/whoop?code=")
    code, state = answer.get("code", [""])[0], answer.get("state", [""])[0]
    if not code or not _state or not secrets.compare_digest(state, _state):
        raise ValueError("That WHOOP sign-in didn't start here. Try again from Connections.")
    _state = ""
    try:
        _token(_load(), grant_type="authorization_code", code=code, redirect_uri=REDIRECT)
    except requests.HTTPError as e:
        raise ValueError("WHOOP didn't accept that. Copy both codes again, and paste the address within a minute or so.") from e


def _local(stamp: str, offset: str | None) -> datetime:
    """WHOOP gives times in UTC, and separately the zone the user was in."""
    offset = offset or "Z"
    minutes = 0 if offset == "Z" else int(offset[1:3]) * 60 + int(offset[-2:])
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")) + timedelta(minutes=-minutes if offset[0] == "-" else minutes)


def summarize(cycles: list, recovery: list, sleep: list, workouts: list) -> dict:
    """WHOOP's day, a "cycle", runs from one sleep to the next. Everything is matched to its cycle, never to its place in a list."""
    scored = lambda records: [r for r in records if r.get("score_state", "SCORED") == "SCORED" and r.get("score")]
    cycles = sorted(cycles, key=lambda c: c["start"], reverse=True)
    nights = {s["id"]: s for s in scored(sleep) if not s.get("nap")}
    recovered = {r["cycle_id"]: r for r in scored(recovery)}
    days = []
    for c in cycles:
        r, day = recovered.get(c["id"]), {"strain": round((c.get("score") or {}).get("strain") or 0, 1)}
        night = nights.get(r["sleep_id"]) if r else None
        # The day belongs to the morning you woke up, not the evening you fell asleep.
        woke = _local(night["end"], night.get("timezone_offset")) if night else _local(r["created_at"], c.get("timezone_offset")) if r else None
        if not woke:
            continue
        s = r["score"]
        day |= {"date": woke.date().isoformat(), "recovery": round(s["recovery_score"]), "hrv": round(s["hrv_rmssd_milli"]),
                "resting_hr": round(s["resting_heart_rate"]), "sleep_hours": None, "sleep_score": None}
        if night:
            stages = night["score"]["stage_summary"]
            day["sleep_hours"] = round((stages["total_in_bed_time_milli"] - stages["total_awake_time_milli"]) / 3.6e6, 1)
            day["sleep_score"] = night["score"].get("sleep_performance_percentage")
        days.append(day)
    now = days[0] if days and cycles[0]["id"] in recovered else None  # nothing yet if last night isn't scored
    out = {"recovery": now, "days": days[:14], "usual_hrv": round(sum(d["hrv"] for d in days) / len(days)) if days else None,
           "sleep_hours": now and now["sleep_hours"], "sleep_score": now and now["sleep_score"], "read_on": now and now["date"], "activities": []}
    for w in sorted(scored(workouts), key=lambda w: w["start"], reverse=True):
        score, start = w["score"], _local(w["start"], w.get("timezone_offset"))
        out["activities"].append({
            "date": start.date().isoformat(), "start": start.strftime("%Y-%m-%dT%H:%M"), "type": (w.get("sport_name") or "activity").lower().removesuffix("_msk").replace("_", " "),
            "length": round((_local(w["end"], None) - _local(w["start"], None)).total_seconds() / 60),
            "miles": round((score.get("distance_meter") or 0) / 1609.344, 1), "strain": round(score.get("strain") or 0, 1),
            "avg_hr": score.get("average_heart_rate"), "max_hr": score.get("max_heart_rate"), "calories": round((score.get("kilojoule") or 0) / 4.184)})
    return out


def read() -> dict:
    saved = _load()
    if saved.get("expires", 0) < time.time():
        saved = _token(saved, grant_type="refresh_token", refresh_token=saved["refresh_token"], scope="offline")

    def get(path: str, days: int) -> list:
        records, more = [], None
        start = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        while True:
            response = requests.get(f"{SITE}/developer/v2/{path}", timeout=20, params={"limit": 25, "start": start} | (
                {"nextToken": more} if more else {}), headers={"Authorization": f"Bearer {saved['access_token']}"})
            response.raise_for_status()
            page = response.json()
            records += page.get("records") or []
            more = page.get("next_token")
            if not more or len(records) > 300:
                return records
    return summarize(get("cycle", 30), get("recovery", 30), get("activity/sleep", 30), get("activity/workout", 56))
