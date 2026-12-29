"""Decides which of Claude's actions may run, and which need your yes first.

This is code, not a prompt, so nothing Claude reads in an email, syllabus or web page can skip it.
"""
from collections.abc import Awaitable, Callable
import json
import re
from urllib.parse import urlsplit

from .store import normalize, parse, is_day

READ = {"list", "get", "search", "read", "find", "query", "suggest"}
WRITE = {"create", "update", "delete", "send", "reply", "forward", "trash", "untrash", "label", "unlabel", "mark",
         "unmark", "respond", "set", "add", "remove", "push", "log", "book", "cancel", "move", "save", "upload",
         "download", "apply", "upsert", "edit", "write", "share", "copy", "refetch", "invite", "pin"}
PLAIN_EVENT = {"summary", "startTime", "endTime", "allDay", "description", "location", "timeZone"}


def spoken_time(start: str, end: str = "") -> str:
    s = parse(start)
    text = f"{s:%A, %B} {s.day}"
    if is_day(start):
        return text
    clock = lambda t: f"{t.hour % 12 or 12}{f':{t.minute:02}' if t.minute else ''} {'AM' if t.hour < 12 else 'PM'}"
    text += f" at {clock(s)}"
    return text + (f" to {clock(parse(end))}" if end and not is_day(end) else "")


def details(args: dict) -> str:
    """Everything Claude is about to send, one readable line per part."""
    lines = []
    for key, value in args.items():
        label = re.sub(r"(?<=[a-z])(?=[A-Z])|_", " ", key).capitalize()
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        lines.append(f"{label}: {text}")
    return "\n".join(lines)


def _event_key(title: str, start: str, end: str) -> tuple:
    return title.casefold().strip(), normalize(start), normalize(end)


class Gate:
    def __init__(self, store, confirm: Callable[[str, str], Awaitable[bool]]):
        self.store = store
        self.confirm = confirm
        self.approved: set[tuple] = set()  # calendar events already approved on the review card
        self.deletable: set[str] = set()   # calendar events a change you approved replaces
        self.senders: dict[str, str] = {}  # who sent each email, so a reply can say who it goes to
        self.seen: set[str] = set()        # web addresses you gave, or that a search or a page showed

    def approve_events(self, items: list[dict]) -> None:
        self.approved |= {_event_key(i["title"], i["start"], i["end"]) for i in items if i["end"]}

    def saw(self, text: str) -> None:
        self.seen |= {u.rstrip(".,;:!?)]}'\"") for u in re.findall(r"https?://[^\s<>\"\\]+", text)}

    def saw_mail(self, value) -> None:
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                return
        if isinstance(value, dict) and isinstance(value.get("sender"), str) and isinstance(value.get("id"), str):
            self.senders[value["id"]] = value["sender"]
        for part in value.values() if isinstance(value, dict) else value if isinstance(value, list) else ():
            if isinstance(part, (dict, list, str)):
                self.saw_mail(part)

    async def address(self, url: str) -> str | None:
        """None if this web page may be opened. Pages nobody showed Jarvis need your yes."""
        host = urlsplit(url).hostname or ""
        if not url.startswith(("https://", "http://")) or "." not in host or host.endswith((".local", ".internal")) or re.fullmatch(r"[\d.]+", host):
            return "That isn't a public website."
        plain = re.fullmatch(r"https?://[^/?#]+/?", url) and host.removeprefix("www.").count(".") == 1  # just a site's front page
        if plain or url in self.seen or await self.confirm(f"Open a page on {host}?", url):
            return None
        return "The user said no."

    async def check(self, tool: str, args: dict) -> str | None:
        """None means go ahead. Otherwise, the reason it was blocked."""
        if tool in ("ToolSearch", "WebSearch") or tool.startswith("mcp__jarvis__"):
            return None  # Jarvis's own tools ask for themselves
        if tool == "WebFetch":
            # An address Claude made up could carry your private details to a stranger's site, so those need a yes.
            return await self.address(str(args.get("url", "")))
        if not tool.startswith("mcp__"):
            return "Jarvis doesn't use this tool."
        action = tool.rsplit("__", 1)[-1]
        words = set(re.split(r"[_\W]+", action.lower()))
        if words & READ and not words & WRITE:
            return None
        if action == "create_event" and self._already_approved(args):
            return None
        if action == "delete_event" and args.get("eventId") in self.deletable:
            self.deletable.remove(args["eventId"])
            return None
        if await self.confirm(self.describe(tool, args), details(args)):
            return None
        return "The user said no. Nothing was changed. Don't try again unless they ask."

    def _already_approved(self, args: dict) -> bool:
        if set(args) - PLAIN_EVENT:  # guests, repeats and so on were not on the card
            return False
        try:
            start, end = args["startTime"], args["endTime"]
            if args.get("allDay"):
                start, end = start[:10], end[:10]
            key = _event_key(args["summary"], start, end)
        except (KeyError, ValueError):
            return False
        if key not in self.approved:
            return False
        self.approved.remove(key)
        return True

    def describe(self, tool: str, args: dict) -> str:
        action = tool.rsplit("__", 1)[-1]
        known = next((e for e in self.store.data["calendar"] if e["id"] == args.get("eventId")), None)
        name = f"{known['title']}, {spoken_time(known['start'], known['end'])}" if known else "that event"
        guests = [a.get("email", "someone") for k in ("attendees", "addedAttendees") for a in args.get(k) or []]
        guests += args.get("attendeeEmails") or args.get("addedAttendeeEmails") or []
        invite = f" and invite {', '.join(guests)}" if guests else ""
        try:
            when = spoken_time(args["startTime"][:10] if args.get("allDay") else args["startTime"],
                               args.get("endTime", "")) if args.get("startTime") else ""
        except ValueError:
            when = "at an unclear time"
        if action == "create_event":
            repeats = ", repeating" if args.get("recurrenceData") else ""
            return f"Add {args.get('summary', 'an event')}, {when}{repeats}{invite}?"
        if action == "update_event":
            changes = [f"move it to {when}"] if when else []
            changes += [f"rename it to {args['summary']}"] if args.get("summary") else []
            return f"Change {name}: {' and '.join(changes) or 'edit the details on screen'}{invite}?"
        if action == "delete_event":
            return f"Delete {name}?"
        sender = self.senders.get(args.get("messageId"), "")
        to = ", ".join((args.get("to") or ([sender] if action == "reply" and sender else [])) + (args.get("cc") or []) + (args.get("bcc") or []))
        if action == "reply":
            return f"Send the reply on screen{f' to {to}' if to else ''}{' and everyone else on that email' if args.get('replyAll') else ''}?"
        if action == "send_message":
            return f"Send the email on screen{f' to {to}' if to else ''}?"
        if action == "create_draft":
            return f"Save a draft email{f' to {to}' if to else ''}?"
        app = tool.split("__")[1].removeprefix("claude_ai_").replace("_", " ")
        return f"Use {app} to {action.replace('_', ' ')}? The details are on screen."
