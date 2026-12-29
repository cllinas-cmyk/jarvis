"""Syllabi, schedule screenshots and notes you drop onto the screen."""
import base64
import io
import re
import subprocess

from . import config

MAX_BYTES = 20_000_000
IMAGES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}
TEXT = {".txt", ".md", ".csv", ".ics", ".html"}


def names() -> list[str]:
    return sorted(p.name for p in config.folder("files").iterdir() if not p.name.startswith("."))


def save(name: str, data: bytes) -> str:
    name = re.sub(r"[^\w. ()-]", "_", name.replace("\\", "/").rsplit("/", 1)[-1]).lstrip(". ")[-120:] or "file"
    path = config.folder("files") / name
    suffix = path.suffix.lower()
    if suffix not in IMAGES.keys() | TEXT | {".pdf", ".docx", ".heic"}:
        raise ValueError("I can read PDFs, Word files (.docx), pictures and text files.")
    path.write_bytes(data)
    if suffix == ".heic":  # iPhone photos
        jpg = path.with_suffix(".jpg")
        subprocess.run(["sips", "-s", "format", "jpeg", str(path), "--out", str(jpg)], check=True, capture_output=True)
        path.unlink()
        path = jpg
    return path.name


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
    else:
        text = path.read_text(errors="replace")
    return [{"type": "text", "text": f'<file name="{name}">\n{text}\n</file>'}]
