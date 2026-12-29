"""Reads Canvas through your own sign-in: courses, due dates and syllabi. Nothing else.

It only ever asks Canvas to show things. It has no way to submit, post, open a quiz, or read grades and messages.
"""
from datetime import datetime, timedelta
import re

from . import files
from .store import EXAM, normalize

FILE = re.compile(r"/files/(\d+)")
COURSE = "/api/v1/courses?enrollment_state=active&include[]=syllabus_body&include[]=term&per_page=50"


def _code(course: dict) -> str:
    code = course.get("course_code") or course.get("name") or "Course"
    m = re.search(r"\b([A-Z]{3,4})[ -]?(\d{3}[A-Z]?)\b", code)
    return m[1] + m[2] if m else code[:30]


async def signed_in(browser, base: str) -> bool:
    return bool(await browser.json(base + "/api/v1/users/self"))


async def courses(browser, base: str, now: datetime | None = None) -> list[dict]:
    now = now or datetime.now()
    found = []
    for c in await browser.json(base + COURSE) or []:
        end = (c.get("term") or {}).get("end_at") or c.get("end_at")
        if c.get("id") and not c.get("access_restricted_by_date") and not (
                end and datetime.fromisoformat(normalize(end.replace("Z", "+00:00"))) < now - timedelta(days=7)):
            found.append({"id": c["id"], "code": _code(c), "syllabus": c.get("syllabus_body") or ""})
    return found


async def assignments(browser, base: str, course: dict) -> list[dict]:
    items = []
    for a in await browser.json(f"{base}/api/v1/courses/{course['id']}/assignments?per_page=100&order_by=due_at") or []:
        if not a.get("due_at"):
            continue
        link = a.get("html_url") or ""
        items.append({"id": f"canvas:event-assignment-{a['id']}", "kind": "assignment",
                      "title": (a.get("name") or "Untitled").strip(), "course": course["code"],
                      "start": normalize(a["due_at"].replace("Z", "+00:00")), "end": "", "notes": "",
                      "test": bool(EXAM.search(a.get("name") or "")),
                      "url": link if link.startswith("https://") else ""})
    return items


async def syllabus(browser, base: str, course: dict) -> str | None:
    """Save a course's syllabus with the dropped-in files. Returns its name, or None if there isn't one."""
    api, wanted = f"{base}/api/v1/courses/{course['id']}", []
    wanted += FILE.findall(course["syllabus"])
    for m in await browser.json(f"{api}/modules?include[]=items&per_page=50") or []:
        wanted += [str(i["content_id"]) for i in m.get("items") or []
                   if i.get("type") == "File" and "syllab" in (i.get("title") or "").lower()]
    wanted += [str(f["id"]) for f in await browser.json(f"{api}/files?search_term=syllab&per_page=10") or []]
    for file_id in dict.fromkeys(wanted[:6]):
        info = await browser.json(f"{api}/files/{file_id}")
        name = (info or {}).get("display_name") or ""
        if not info or not info.get("url") or not re.search(r"\.(pdf|docx)$", name, re.I) or info.get("size", 0) > files.MAX_BYTES:
            continue
        if body := await browser.download(info["url"]):
            return files.save(f"{course['code']} syllabus{name[name.rindex('.'):].lower()}", body)
    text = re.sub(r"<[^>]+>", " ", course["syllabus"])
    if len(text.split()) > 60:
        return files.save(f"{course['code']} syllabus.html", course["syllabus"].encode())
    return None
