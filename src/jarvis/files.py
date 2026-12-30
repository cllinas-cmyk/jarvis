"""Syllabi, schedule screenshots and notes you drop onto the screen."""
import base64
import io
import re
import subprocess
import uuid

from . import config

MAX_BYTES = 20_000_000
IMAGES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}
SHEETS = {".xlsx", ".xlsm"}
TEXT = {".txt", ".md", ".csv", ".ics", ".html"}


def names() -> list[str]:
    return sorted(p.name for p in config.folder("files").iterdir() if not p.name.startswith("."))


def save(name: str, data: bytes, fresh: bool = False) -> str:
    name = re.sub(r"[^\w. ()-]", "_", name.replace("\\", "/").rsplit("/", 1)[-1]).lstrip(". ")[-120:] or "file"
    path = config.folder("files") / name
    suffix = path.suffix.lower()
    if suffix in {".numbers", ".pages", ".xls", ".doc"}:
        raise ValueError(f"I can't open {suffix} files. Export it as a PDF and drop that in, or drop in a screenshot of it.")
    if suffix not in IMAGES.keys() | TEXT | SHEETS | {".pdf", ".docx", ".heic"}:
        raise ValueError("I can read PDFs, Word (.docx), Excel (.xlsx), pictures and text files.")
    n = 2
    while fresh and path.exists() and path.read_bytes() != data:  # another class may have a "syllabus.pdf" too
        path, n = path.with_name(f"{re.sub(r' [(][0-9]+[)]$', '', path.stem)} ({n}){path.suffix}"), n + 1
    path.write_bytes(data)
    if suffix == ".heic":  # iPhone photos
        jpg = path.with_suffix(".jpg")
        subprocess.run(["sips", "-s", "format", "jpeg", str(path), "--out", str(jpg)], check=True, capture_output=True)
        path.unlink()
        path = jpg
    return path.name


def put_away(name: str) -> None:
    """Delete a file, in a way that can be undone."""
    if name in names():
        (config.folder("files") / name).replace(config.folder("deleted files") / name)


def bring_back(name: str) -> None:
    path = config.folder("deleted files") / name
    if path.parent == config.folder("deleted files") and path.is_file() and name not in names():
        path.replace(config.folder("files") / name)


PICTURE = re.compile(r"[a-f0-9]{32}\.(png|jpg|jpeg|gif|webp)")


def save_picture(name: str, data: bytes) -> str:
    """Keep a picture for a page. Returns the name it's served under."""
    suffix = "." + name.rsplit(".", 1)[-1].lower()
    folder, base = config.folder("pictures"), uuid.uuid4().hex
    if suffix == ".heic":
        raw = folder / f"{base}.heic"
        raw.write_bytes(data)
        subprocess.run(["sips", "-s", "format", "jpeg", str(raw), "--out", str(folder / f"{base}.jpg")], check=True, capture_output=True)
        raw.unlink()
        return f"{base}.jpg"
    if suffix not in IMAGES:
        raise ValueError("That kind of picture won't open. Try a PNG or JPG.")
    (folder / (base + suffix)).write_bytes(data)
    return base + suffix


def _sheets(path) -> str:
    """Every sheet as plain rows. Dates come out as 2027-01-04."""
    import openpyxl
    try:
        book = openpyxl.load_workbook(io.BytesIO(path.read_bytes()), read_only=True, data_only=True)
    except Exception:  # openpyxl raises all sorts for a damaged or locked file
        raise ValueError("I couldn't open that spreadsheet. Export it as a PDF and drop that in.") from None
    out = []
    for sheet in book.worksheets:
        out.append(f"Sheet: {sheet.title}")
        for row in sheet.iter_rows(max_row=2000, max_col=60, values_only=True):
            cells = [str(c).removesuffix(" 00:00:00") if c is not None else "" for c in row]
            if any(cells):
                out.append(" | ".join(cells).rstrip(" |"))
    return "\n".join(out)[:120_000]


def blocks(name: str) -> list[dict]:
    """The file as message content Claude can read."""
    if name not in names():
        raise ValueError(f"No file called {name}")
    path = config.folder("files") / name
    suffix = path.suffix.lower()
    if suffix == ".pdf" or suffix in IMAGES:
        source = {"type": "base64", "media_type": IMAGES.get(suffix, "application/pdf"),
                  "data": base64.standard_b64encode(path.read_bytes()).decode()}
        return [{"type": "image" if suffix in IMAGES else "document", "source": source}]
    if suffix == ".docx":
        import docx
        document = docx.Document(io.BytesIO(path.read_bytes()))
        lines = []
        for part in document.iter_inner_content():
            lines += [part.text] if hasattr(part, "text") else [" | ".join(c.text for c in r.cells) for r in part.rows]
        text = "\n".join(lines)
    elif suffix in SHEETS:
        text = _sheets(path)
    else:
        text = path.read_text(errors="replace")
    return [{"type": "text", "text": f'<file name="{name}">\n{text}\n</file>'}]
