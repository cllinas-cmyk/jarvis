"""Pages, classes and the School tab: the storage, then the real screen in a browser."""
import asyncio
from datetime import date, timedelta
import json

from aiohttp import FormData
import pytest

from jarvis import config, files, notebook
from jarvis.notebook import Notebook, belongs, to_doc, to_markdown
from jarvis.store import Store, school_item
from jarvis.tools import make_tools
from test_app import aiohttp_like, setup, until  # noqa: F401

DAY = lambda n: (date.today() + timedelta(days=n)).isoformat()


@pytest.fixture
def book(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "HOME", tmp_path / "home")
    return Notebook()


def test_markdown_both_ways():
    text = ("# Hi **you**\npara *it* `code` ==key== ~~no~~ [a](https://x.y/z) 2*3*4\n- one\n    - two\n- [ ] do\n    - [x] part\n1. a\n2. b\n"
            "| A | B |\n| --- | --- |\n| 1 | x\\|y |\n> quote\n---\n```\nk = 1\n```")
    assert to_markdown(to_doc(text)) == text
    for _, template in notebook.TEMPLATES.values():
        assert to_doc(template)["content"]
    link = to_doc("[x](javascript:alert(1))")
    assert "marks" not in json.dumps(link)


def test_a_late_save_never_overwrites(book):
    page = book.create("Chem")
    assert book.write(page["id"], to_doc("one"), base=1)
    assert not book.write(page["id"], to_doc("stale"), base=1)
    book.append(page["id"], "- [ ] milk")
    assert book.markdown(page["id"]) == "one\n- [ ] milk"
    assert Notebook().markdown(page["id"]) == "one\n- [ ] milk"  # it's on disk
    book.go_back(page["id"], page["history"][-1]["at"])
    assert book.markdown(page["id"]) == "one"
    with pytest.raises(ValueError):
        book.write(page["id"], {"type": "nonsense"})


def test_trash_and_moving(book):
    top, kid = book.create("Top"), None
    kid = book.create("Kid", parent=top["id"])
    grandkid = book.create("Grandkid", parent=kid["id"])
    with pytest.raises(ValueError):
        book.change(top["id"], parent=grandkid["id"])
    with pytest.raises(ValueError):
        book.destroy(kid["id"])
    book.trash(kid["id"])
    book.trash(top["id"])
    book.restore(top["id"])  # the kid was deleted on its own, so it stays
    assert not top["trashed"] and kid["trashed"] and grandkid["trashed"]
    book.trash(top["id"])
    book.restore(kid["id"])
    assert kid["parent"] == "" and not grandkid["trashed"]
    book.destroy(top["id"])
    assert set(Notebook().pages) == {kid["id"], grandkid["id"]}


def test_bad_ids_stay_out_of_the_disk(book):
    for bad in ("../../etc", "x", "A" * 12):
        with pytest.raises(ValueError):
            book.create(page_id=bad)


def test_classes_from_canvas_come_once(book):
    book.create("Chem 103", kind="class")
    seen = book.add_courses(["26F-CHEM103-010", "26F-BISC 207-011", "Honors"], [])
    assert sorted(p["title"] for p in book.classes()) == ["BISC207", "Chem 103", "Honors"]
    bio = next(p for p in book.classes() if p["title"] == "BISC207")
    book.trash(bio["id"])
    assert book.add_courses(["26F-BISC 207-011"], seen) == []
    assert belongs({"title": "CHEM103 Exam 1", "course": ""}, book.classes()[0])
    assert not belongs({"title": "Gym", "course": ""}, book.classes()[0])


def test_edit_delete_and_undo(tmp_path):
    store = Store(tmp_path / "s.json")
    store.data["canvas"] = [{"id": "canvas:1", "kind": "assignment", "title": "Essay", "course": "ENGL110", "start": DAY(2), "end": "", "notes": "", "url": "https://c/1"}]
    mine = store.add([school_item({"kind": "exam", "title": "Exam 1", "day": DAY(3), "at": "10:00"})])[0]
    assert mine["end"] == DAY(3) + "T11:00"
    store.change("canvas:1", school_item({"kind": "assignment", "title": "Essay draft", "day": DAY(4), "at": "23:59"}))
    work = store.school(date.today())["todo"][0]
    assert (work["title"], work["days"], work["url"]) == ("Essay draft", 4, "https://c/1")
    store.data["canvas"][0]["notes"] = "new from Canvas"  # a refresh doesn't undo your edit
    assert store.school(date.today())["todo"][0]["title"] == "Essay draft"
    for i in ("canvas:1", mine["id"]):
        store.take_off(i)
    assert store.all_items() == [] and store.school(date.today())["exams"] == []
    for i in ("canvas:1", mine["id"]):
        store.put_back(i)
    assert len(store.all_items()) == 2
    for bad in ({"title": ""}, {"day": ""}, {"until": "09:00"}, {"kind": "shift"}):
        with pytest.raises(ValueError):
            school_item({"kind": "exam", "title": "x", "day": DAY(1), "at": "10:00"} | bad)


def test_same_named_files_are_both_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "HOME", tmp_path / "home")
    assert [files.save("syllabus.txt", d, fresh=True) for d in (b"a", b"b", b"a", b"c")] == ["syllabus.txt", "syllabus (2).txt", "syllabus.txt", "syllabus (3).txt"]
    files.put_away("syllabus.txt")
    assert "syllabus.txt" not in files.names()
    files.bring_back("../state.json")
    files.bring_back("syllabus.txt")
    assert "syllabus.txt" in files.names()


async def test_jarvis_uses_the_pages(setup):  # noqa: F811
    hub, client, mine = setup
    tools = {t.name: t.handler for t in make_tools(hub)}
    out = lambda r: json.loads(r["content"][0]["text"])
    chem = hub.notebook.create("CHEM103", kind="class")
    hub.store.add([school_item({"kind": "exam", "title": "Exam 1", "course": "CHEM103", "day": DAY(3)})])
    made = out(await tools["write_page"]({"title": "Bonds", "text": "- [ ] read ch 2\n- [ ] lab", "inside": chem["id"]}))["made"]
    await tools["add_to_page"]({"id": made, "text": "Ionic means **giving**"})
    await tools["tick_on_page"]({"id": made, "words": "lab", "done": True})
    await tools["fill_class_details"]({"id": chem["id"], "professor": "Dr. Lee"})
    page = out(await tools["read_page"]({"id": chem["id"]}))
    assert page["pages_inside"][0]["title"] == "Bonds" and page["exams"][0]["title"] == "Exam 1" and page["details"]["professor"] == "Dr. Lee"
    assert out(await tools["search_pages"]({"words": "ionic giving"}))[0]["id"] == made
    assert "- [x] lab" in out(await tools["read_page"]({"id": made}))["text"]
    said = []
    async def no(question, detail=""):
        said.append(question)
        return False
    hub.confirm = no
    await tools["rewrite_page"]({"id": made, "text": "gone"})
    await tools["trash_page"]({"id": made})
    await tools["change_item"]({"id": hub.store.data["items"][0]["id"], "start": DAY(5)})
    assert len(said) == 3 and "Ionic" in hub.notebook.markdown(made) and not hub.notebook.pages[made]["trashed"]


async def test_pictures_are_only_for_this_page(setup):  # noqa: F811
    hub, client, mine = setup
    page = hub.notebook.create("P")
    def form(name, data):
        f = FormData()
        f.add_field("file", data, filename=name)
        return f
    r = await client.post(f"/upload?page={page['id']}", headers=mine, data=form("a.png", b"png"))
    src = (await r.json())["picture"]
    same = {"Sec-Fetch-Site": "same-origin"}
    assert await (await client.get(src, headers=same)).read() == b"png"
    assert (await client.get(src, headers={"Sec-Fetch-Site": "cross-site"})).status == 403
    assert (await client.get("/picture/state.json", headers=same)).status == 404
    assert (await client.get("/picture/..%2Fstate.json", headers=same)).status == 404
    assert (await client.post(f"/upload?page={page['id']}", headers=mine, data=form("a.svg", b"<svg>"))).status == 400
    assert (await client.post(f"/upload?page={page['id']}", headers=mine, data=form("slides.pdf", b"%PDF"))).status == 200
    assert hub.notebook.pages[page["id"]]["files"] == ["slides.pdf"] and hub.brain.seen == []


async def test_writing_on_the_real_screen(setup):  # noqa: F811
    from playwright.async_api import async_playwright
    hub, client, mine = setup
    chem = hub.notebook.create("CHEM103", kind="class")
    async with async_playwright() as p:
        browser = await p.chromium.launch(channel="chromium")
        page, errors = await browser.new_page(viewport={"width": 1440, "height": 900}), []
        page.set_default_timeout(5000)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        await page.goto(f"http://127.0.0.1:{client.port}/")

        # School: add, edit, finish, delete, undo
        await page.click("nav [data-tab=school]")
        await page.click("#add-work")
        await page.fill("#sheet input >> nth=0", "Problem set 3")
        await page.select_option("#sheet select", "CHEM103")
        await page.fill("#sheet input[type=date]", DAY(1))
        await page.click("#sheet button.main")
        await page.wait_for_selector("#all-due >> text=Problem set 3")
        await page.click("[aria-label='Edit Problem set 3']")
        await page.fill("#sheet input >> nth=0", "Problem set 4")
        await page.click("#sheet button.main")
        await page.click("[aria-label='Delete Problem set 4']")
        await page.wait_for_selector("#all-due >> text=Problem set 4", state="detached")
        await page.click("#toast button")
        await page.wait_for_selector("#all-due >> text=Problem set 4")

        # Its class page, then notes inside it
        await page.click(".class-card >> text=CHEM103")
        await page.wait_for_selector("#class-parts >> text=Problem set 4")
        await page.click("text=+ New notes")
        await page.fill("#page-title", "Lecture 1")
        await page.click("#editor .tiptap")
        await page.keyboard.press("Control+End")
        await page.keyboard.press("Enter")
        await page.keyboard.type("/quote")
        await page.keyboard.press("Enter")
        await page.keyboard.type("Atoms share")
        async with asyncio.timeout(5):
            while not (notes := [n for n in hub.notebook.pages.values() if n["title"] == "Lecture 1" and "Atoms share" in hub.notebook.markdown(n["id"])]):
                await asyncio.sleep(.05)
        assert notes[0]["parent"] == chem["id"] and "> Atoms share" in hub.notebook.markdown(notes[0]["id"])

        # Jarvis adds something while you're typing, and both survive
        await page.keyboard.type(" electrons")
        hub.page_changed(notes[0]["id"], added=hub.notebook.append(notes[0]["id"], "- [ ] from Jarvis"))
        await page.wait_for_selector("#editor >> text=from Jarvis")
        await page.keyboard.type("!")
        await page.click("nav [data-tab=home]")  # leaving saves straight away
        async with asyncio.timeout(5):
            while "electrons!" not in (text := hub.notebook.markdown(notes[0]["id"])):
                await asyncio.sleep(.05)
        assert text.count("from Jarvis") == 1

        # Find it again, and ask about it
        await page.keyboard.press("Control+k")
        await page.fill("#find-words", "share electrons")
        await page.click("#find-list >> text=Lecture 1")
        await page.wait_for_selector("#editor >> text=from Jarvis")
        await page.fill("#text", "Sum this up")
        await page.press("#text", "Enter")
        await page.wait_for_selector("#said >> text=Hi there.")
        assert notes[0]["id"] in hub.brain.seen[-1][0]
        await page.click("#page-more")
        await page.click(".popup >> text=Delete")
        await page.click("#toast button")
        async with asyncio.timeout(5):
            while notes[0]["trashed"] or not notes[0]["version"]:
                await asyncio.sleep(.05)
        assert errors == []
        await browser.close()
