"""Your pages: notes, lists and one home for each class. Each page is its own private file on this Mac."""
from datetime import datetime
import json
import re
import time
import uuid

from . import config

ID = re.compile(r"[a-f0-9]{12}")
CODE = re.compile(r"[A-Za-z]{2,5}[ -]?\d{3}[A-Za-z]?")
INFO = ("professor", "where", "when", "office", "email")
KEEP = 12            # earlier versions kept for each page
APART = 600          # seconds between them
LARGEST = 3_000_000  # characters in one page
SHOWN = ("id", "title", "icon", "parent", "kind", "course", "info", "files", "updated", "star", "trashed", "order")

TEMPLATES = {
    "Class notes": ("📝", "## Big idea\n\n\n## Notes\n- \n\n## Words to know\n| Word | Meaning |\n|---|---|\n|  |  |\n\n## Questions I still have\n- [ ] "),
    "Study guide": ("🧠", "## What's on the exam\n- [ ] \n\n## Must know\n- \n\n## Practice questions\n1. \n\n## What I keep getting wrong\n- "),
    "To-do list": ("✅", "## Today\n- [ ] \n\n## This week\n- [ ] \n\n## Someday\n- [ ] "),
    "Weekly plan": ("🗓️", "## Top 3 this week\n1. \n\n## Monday\n- [ ] \n\n## Tuesday\n- [ ] \n\n## Wednesday\n- [ ] \n\n## Thursday\n- [ ] \n\n## Friday\n- [ ] \n\n## Weekend\n- [ ] "),
    "Meeting": ("👥", "**Who's here:** \n\n## Talked about\n- \n\n## Decided\n- \n\n## To do\n- [ ] "),
}


# --- between Markdown, which Claude reads and writes, and the editor's format

INLINE = re.compile(r"(`[^`\n]+`)|(\*\*(?=\S).+?(?<=\S)\*\*)|(~~(?=\S).+?(?<=\S)~~)|(==(?=\S).+?(?<=\S)==)|((?<![\w*])\*(?=[^\s*]).+?(?<=[^\s*])\*(?![\w*]))|"
                    r"(\[[^\]\n]+\]\((?:https?://|mailto:)[^\s)]+\))")
BLOCK = re.compile(r"^(\s*)(?:([-*+])\s+\[([ xX])\](?:\s+|$)(.*)|([-*+])(?:\s+|$)(.*)|(\d+)[.)](?:\s+|$)(.*))$")


def _inline(text: str, marks: tuple = ()) -> list[dict]:
    out, at = [], 0

    def put(piece: str, *more):
        if piece:
            out.append({"type": "text", "text": piece} | ({"marks": list(marks + more)} if marks or more else {}))
    for m in INLINE.finditer(text):
        put(text[at:m.start()])
        at, found = m.end(), m[0]
        if m[1]:
            put(found[1:-1], {"type": "code"})
        elif m[6]:
            label, href = found[1:-1].split("](", 1)
            put(label, {"type": "link", "attrs": {"href": href}})
        else:
            name, size = ("bold", 2) if m[2] else ("strike", 2) if m[3] else ("highlight", 2) if m[4] else ("italic", 1)
            out.extend(_inline(found[size:-size], marks + ({"type": name},)))
    put(text[at:])
    return out


def _para(text: str, kind: str = "paragraph", **attrs) -> dict:
    node = {"type": kind} | ({"attrs": attrs} if attrs else {})
    return node | ({"content": inside} if (inside := _inline(text.strip())) else {})


def _lists(lines: list[tuple[int, str, bool, str]]) -> list[dict]:
    """Nested lists from (indent, kind, ticked, text) lines."""
    out, n = [], 0
    while n < len(lines):
        depth, kind, ticked, text = lines[n]
        end = n + 1
        while end < len(lines) and lines[end][0] > depth:
            end += 1
        item = {"type": "taskItem", "attrs": {"checked": ticked}} if kind == "taskList" else {"type": "listItem"}
        item["content"] = [_para(text), *_lists(lines[n + 1:end])]
        if not out or out[-1]["type"] != kind:
            out.append({"type": kind, "content": []})
        out[-1]["content"].append(item)
        n = end
    return out


def to_doc(text: str) -> dict:
    """Markdown as an editor document."""
    lines, out, n = text.replace("\r", "").split("\n"), [], 0
    while n < len(lines):
        line = lines[n]
        if line.strip().startswith("```"):
            end = next((k for k in range(n + 1, len(lines)) if lines[k].strip().startswith("```")), len(lines))
            code = "\n".join(lines[n + 1:end])
            out.append({"type": "codeBlock"} | ({"content": [{"type": "text", "text": code}]} if code else {}))
            n = end + 1
        elif m := re.match(r"^(#{1,6})\s+(.*)", line):
            out.append(_para(m[2], "heading", level=min(len(m[1]), 3)))
            n += 1
        elif re.fullmatch(r"\s*([-*_])(\s*\1){2,}\s*", line):
            out.append({"type": "horizontalRule"})
            n += 1
        elif re.fullmatch(r"\s*\|.*\|\s*", line):
            rows = []
            while n < len(lines) and re.fullmatch(r"\s*\|.*\|\s*", lines[n]):
                if not re.fullmatch(r"[\s|:-]*-[\s|:-]*", lines[n]):
                    rows.append([c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", lines[n].strip()[1:-1])])
                n += 1
            wide = max(map(len, rows), default=0)
            if rows:
                out.append({"type": "table", "content": [{"type": "tableRow", "content": [
                    {"type": "tableCell" if r else "tableHeader", "content": [_para(c)]} for c in row + [""] * (wide - len(row))]} for r, row in enumerate(rows)]})
        elif BLOCK.match(line):
            found = []
            while n < len(lines) and (m := BLOCK.match(lines[n])):
                indent = len(m[1].expandtabs(4))
                found.append((indent, "taskList", m[3] in "xX", m[4]) if m[2] else (indent, "bulletList", False, m[6]) if m[5] else (indent, "orderedList", False, m[8]))
                n += 1
            out += _lists(found)
        elif line.lstrip().startswith(">"):
            quote = []
            while n < len(lines) and lines[n].lstrip().startswith(">"):
                quote.append(re.sub(r"^\s*>\s?", "", lines[n]))
                n += 1
            out.append({"type": "blockquote", "content": to_doc("\n".join(quote))["content"]})
        elif line.strip():
            out.append(_para(line))
            n += 1
        else:
            n += 1
    return {"type": "doc", "content": out or [{"type": "paragraph"}]}


def _words(node: dict) -> str:
    """The writing inside one block, with its bold and links as Markdown."""
    out = []
    for part in node.get("content") or []:
        if part.get("type") == "hardBreak":
            out.append("\n")
        text = part.get("text") or ""
        for mark in part.get("marks") or []:
            around = {"bold": "**", "italic": "*", "strike": "~~", "code": "`", "highlight": "=="}.get(mark["type"], "")
            text = f"[{text}]({mark['attrs']['href']})" if mark["type"] == "link" else f"{around}{text}{around}"
        out.append(text)
    return "".join(out)


def to_markdown(doc: dict, name=lambda page_id: "", indent: str = "") -> str:
    out = []
    for n, node in enumerate(doc.get("content") or [], 1):
        kind, inside, attrs = node.get("type"), node.get("content") or [], node.get("attrs") or {}
        if kind == "heading":
            out.append(f"{'#' * attrs.get('level', 1)} {_words(node)}")
        elif kind in ("bulletList", "orderedList", "taskList"):
            for k, item in enumerate(inside, 1):
                mark = f"{k}." if kind == "orderedList" else "-" if kind == "bulletList" else f"- [{'x' if (item.get('attrs') or {}).get('checked') else ' '}]"
                body = to_markdown(item, name).split("\n")
                out.append(f"{mark} {body[0]}" + "".join(f"\n    {line}" for line in body[1:] if line))
        elif kind == "table":
            rows = [[" ".join(_words(p) for p in cell.get("content") or []).replace("|", "\\|") for cell in row.get("content") or []] for row in inside]
            if rows:
                out.append("\n".join(f"| {' | '.join(r)} |" for r in [rows[0], ["---"] * len(rows[0]), *rows[1:]]))
        elif kind == "codeBlock":
            out.append(f"```\n{_words(node)}\n```")
        elif kind in ("blockquote", "callout"):
            out.append("\n".join(f"> {line}" for line in to_markdown(node, name).split("\n")))
        elif kind == "horizontalRule":
            out.append("---")
        elif kind == "image":
            out.append("(picture)")
        elif kind == "pageLink":
            out.append(f"(page: {name(attrs.get('id', '')) or 'deleted'}, id {attrs.get('id')})")
        elif kind in ("details", "detailsContent"):
            out.append(to_markdown(node, name))
        else:
            out.append(_words(node))
    return "\n".join(out)


def empty(doc: dict) -> bool:
    return not to_markdown(doc).strip()


WELCOME = """This is your space. Click anywhere and start typing. Everything saves by itself.

## Try these
- [ ] Type / on an empty line to add a list, a table, a picture or a page
- [ ] Select some words to make them bold, highlighted or a link
- [ ] Hover over a line and drag the dots to move it
- [ ] Drop in a picture or a file, like a syllabus or slides
- [ ] Press Command and K to find any page

## Jarvis can help
- "Add milk to my to-do list"
- "Turn my chem notes into a study guide"
- "Quiz me on this page"

When you're done with this page, delete it with the ••• menu. It goes to the trash, so nothing is lost by accident.
"""


# --- classes

def code_of(text: str) -> str:
    """'26S-CHEM 103-010' -> 'CHEM103', so names from different places match."""
    return re.sub(r"[ -]", "", m[0]).upper() if (m := CODE.search(text or "")) else ""


def belongs(item: dict, page: dict) -> bool:
    """Whether an assignment, exam or event is for this class."""
    code = code_of(page["course"]) or code_of(page["title"])
    if item.get("course"):
        return item["course"] == page["course"] or bool(code) and code_of(item["course"]) == code
    return bool(code) and code in re.sub(r"[ -]", "", item["title"]).upper()


class Notebook:
    def __init__(self):
        self.folder = config.folder("notebook")
        self.pages: dict[str, dict] = {}
        for path in self.folder.glob("*.json"):
            try:
                page = json.loads(path.read_text())
                self.pages[page["id"]] = page
            except (ValueError, KeyError, TypeError):
                print(f"[notebook] couldn't read {path.name}")  # left where it is, never overwritten

    def _save(self, page: dict) -> None:
        config.write_private(self.folder / f"{page['id']}.json", json.dumps(page))

    def index(self) -> list[dict]:
        return [{k: p[k] for k in SHOWN} for p in sorted(self.pages.values(), key=lambda p: (p["order"], p["created"]))]

    def get(self, page_id: str) -> dict:
        if page_id not in self.pages:
            raise ValueError(f"no page with id {page_id}")
        return self.pages[page_id]

    def view(self, page_id: str) -> dict:
        page = self.get(page_id)
        return {k: page[k] for k in (*SHOWN, "doc", "version")} | {"history": [h["at"] for h in page["history"]]}

    def create(self, title: str = "", parent: str = "", kind: str = "page", icon: str = "", doc: dict | None = None, page_id: str = "", course: str = "") -> dict:
        page_id = page_id or uuid.uuid4().hex[:12]
        if not ID.fullmatch(page_id) or page_id in self.pages:
            raise ValueError("that page id can't be used")
        if parent:
            self.get(parent)
        now = time.time()
        page = {"id": page_id, "title": title[:200], "icon": icon[:8] or ("📚" if kind == "class" else ""), "parent": parent, "kind": "class" if kind == "class" else "page",
                "course": course[:80], "info": {}, "files": [], "star": False, "trashed": 0, "order": now, "created": now, "updated": now, "version": 1,
                "doc": doc or to_doc(""), "history": []}
        self.pages[page_id] = page
        self._save(page)
        return page

    def write(self, page_id: str, doc: dict, base: int | None = None, keep: bool = False) -> bool:
        """Save a page's writing. False if it changed since `base`, so nothing gets overwritten by accident."""
        page = self.get(page_id)
        if base is not None and base != page["version"]:
            return False
        if not isinstance(doc, dict) or doc.get("type") != "doc" or not isinstance(doc.get("content"), list):
            raise ValueError("that isn't a page")
        if len(json.dumps(doc)) > LARGEST:
            raise ValueError("This page is too long to save. Split it into two.")
        if doc == page["doc"]:
            return True
        now = time.time()
        if not empty(page["doc"]) and (keep or not page["history"] or now - page["history"][-1]["at"] > APART):
            page["history"] = [*page["history"], {"at": now, "doc": page["doc"]}][-KEEP:]
        page |= {"doc": doc, "version": page["version"] + 1, "updated": now}
        self._save(page)
        return True

    def append(self, page_id: str, text: str) -> list[dict]:
        page, new = self.get(page_id), to_doc(text)["content"]
        old = [] if empty(page["doc"]) and not any(n.get("type") in ("image", "pageLink") for n in page["doc"]["content"]) else page["doc"]["content"]
        while old and old[-1] == {"type": "paragraph"}:
            old = old[:-1]
        self.write(page_id, {"type": "doc", "content": old + new}, keep=True)
        return new

    def tick(self, page_id: str, words: str, done: bool) -> str:
        """Check off the one to-do that has these words."""
        doc, found, wanted = json.loads(json.dumps(self.get(page_id)["doc"])), [], words.casefold().split()

        def look(node):
            if node.get("type") == "taskItem":
                text = _words((node.get("content") or [{}])[0])
                if all(w in text.casefold() for w in wanted):
                    found.append((node, text))
            for part in node.get("content") or []:
                look(part)
        look(doc)
        fits = [f for f in found if bool((f[0].get("attrs") or {}).get("checked")) != done] or found
        if len(fits) != 1:
            raise ValueError(f"{len(fits)} to-dos match: {'; '.join(t for _, t in fits[:8])}. Use words that fit just one." if fits else "no to-do on that page has those words")
        fits[0][0]["attrs"] = {"checked": done}
        self.write(page_id, doc)
        return fits[0][1]

    def go_back(self, page_id: str, at: float) -> None:
        page = self.get(page_id)
        old = next((h for h in page["history"] if h["at"] == at), None)
        if not old:
            raise ValueError("That version isn't there any more.")
        self.write(page_id, old["doc"], keep=True)

    def change(self, page_id: str, **new) -> dict:
        """Title, icon, star, where it sits, class details or files."""
        page = self.get(page_id)
        for key, most in (("title", 200), ("icon", 8), ("course", 80)):
            if key in new:
                page[key] = str(new[key])[:most]
        if "star" in new:
            page["star"] = bool(new["star"])
        if "order" in new:
            page["order"] = float(new["order"])
        if "kind" in new and new["kind"] in ("page", "class"):
            page["kind"] = new["kind"]
        if "info" in new:
            page["info"] = page["info"] | {k: str(v)[:200] for k, v in new["info"].items() if k in INFO}
        if "files" in new:
            page["files"] = [str(f)[:120] for f in new["files"]][:100]
        if "parent" in new:
            parent = str(new["parent"] or "")
            if parent and (parent == page_id or page_id in self.above(parent)):
                raise ValueError("A page can't go inside itself.")
            page["parent"] = parent
        page["updated"] = time.time()
        self._save(page)
        return page

    def above(self, page_id: str) -> list[str]:
        out = []
        while page_id and page_id in self.pages and page_id not in out:
            out.append(page_id)
            page_id = self.pages[page_id]["parent"]
        return out

    def under(self, page_id: str) -> list[str]:
        """This page and everything inside it."""
        return [p for p in self.pages if page_id in self.above(p)]

    def trash(self, page_id: str) -> None:
        now = time.time()
        for p in map(self.get, self.under(page_id)):
            if not p["trashed"]:
                p["trashed"] = now
                self._save(p)

    def restore(self, page_id: str) -> None:
        page, when = self.get(page_id), self.get(page_id)["trashed"]
        for p in map(self.get, self.under(page_id)):
            if p["trashed"] == when:
                p["trashed"] = 0
                self._save(p)
        if page["parent"] and (page["parent"] not in self.pages or self.pages[page["parent"]]["trashed"]):
            page["parent"] = ""  # its old home is gone, so it goes to the top
            self._save(page)

    def destroy(self, page_id: str) -> None:
        """For good. Only from the trash."""
        if not self.get(page_id)["trashed"]:
            raise ValueError("Move it to the trash first.")
        for p in self.under(page_id):
            if self.pages[p]["trashed"]:
                del self.pages[p]
                (self.folder / f"{p}.json").unlink(missing_ok=True)
            else:
                self.change(p, parent="")

    def markdown(self, page_id: str) -> str:
        return to_markdown(self.get(page_id)["doc"], lambda i: self.pages.get(i, {}).get("title") or "")

    def search(self, words: str, most: int = 12) -> list[dict]:
        """Pages holding every word, names first, with a bit of the text around the match."""
        wanted, out = words.casefold().split(), []
        for page in self.pages.values():
            if page["trashed"]:
                continue
            text = re.sub(r"\s+", " ", re.sub(r"[*#`|~=>]|- \[.\]", " ", to_markdown(page["doc"])))
            title, low = page["title"].casefold(), text.casefold()
            if wanted and not all(w in title or w in low for w in wanted):
                continue
            at = next((low.find(w) for w in wanted if w in low), 0)
            bit = text[max(at - 40, 0):at + 80].strip()
            out.append((-sum(w in title for w in wanted), -page["updated"], {"id": page["id"], "title": page["title"] or "Untitled", "icon": page["icon"], "bit": bit}))
        return [found for *_, found in sorted(out, key=lambda x: x[:2])[:most]]

    def classes(self) -> list[dict]:
        return [p for p in self.pages.values() if p["kind"] == "class" and not p["trashed"]]

    def add_courses(self, courses: list[str], seen: list[str]) -> list[str]:
        """A page for each class Canvas mentions. `seen` keeps ones you deleted from coming back. Returns the new ones."""
        new = []
        for course in dict.fromkeys(c for c in courses if c):
            if course in seen or course in new:
                continue
            new.append(course)
            if not any(belongs({"title": "", "course": course}, p) for p in self.classes()):
                self.create(code_of(course) or course, kind="class", course=course)
        return new


def when(at: float) -> str:
    return datetime.fromtimestamp(at).isoformat(timespec="minutes")
