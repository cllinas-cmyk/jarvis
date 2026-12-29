"""Kokoro: a free, open-source voice (Apache licence) that runs entirely on this Mac.

The files are data, not programs. They come from one exact published version, and any file whose
fingerprint doesn't match the one below is thrown away unopened.
"""
import hashlib
import re
import subprocess
import threading
import wave

import numpy as np
import requests

from . import config

SOURCE = "https://huggingface.co/onnx-community/Kokoro-82M-v1.0-ONNX/resolve/1939ad2a8e416c0acfeecc08a694d14ef25f2231/"
FILES = {
    "onnx/model.onnx": "8fbea51ea711f2af382e88c833d9e288c6dc82ce5e98421ea61c058ce21a34cb",
    "voices/bm_lewis.bin": "b8f671cef828c30e66fdf0b0756a76bba58f6bb3398cbbf27058642acbcedb97",
    "voices/bm_george.bin": "c4b235a4c1f2cd3b939fed08b899ce9385638b763f7b73a59616c4fc9bd6c9bc",
    "voices/bm_daniel.bin": "6b3194bbceffb746733cbc22c8f593dd44e401a71d53895a2dca891bc595a1e8",
}
VOICES = [{"id": "bm_lewis", "name": "Lewis: British, deepest (free)"}, {"id": "bm_george", "name": "George: British (free)"},
          {"id": "bm_daniel", "name": "Daniel: British (free)"}]


def sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+(?=[A-Z\"'])", text.strip()) if s]


def _download(name: str, digest: str):
    path = config.folder("voice") / name.split("/")[-1]
    if path.exists():
        return path  # only ever put in place after its fingerprint matched
    part, seen = path.with_suffix(".part"), hashlib.sha256()
    with requests.get(SOURCE + name, stream=True, timeout=(10, 60)) as response, part.open("wb") as f:
        response.raise_for_status()
        for chunk in response.iter_content(1 << 20):
            seen.update(chunk)
            f.write(chunk)
    if seen.hexdigest() != digest:
        part.unlink()
        raise ValueError(f"{name} didn't match its fingerprint")
    part.rename(path)
    return path


class Playback:
    """Plays a reply sentence by sentence, making the next while one plays. Used like a Popen."""

    def __init__(self, make, text: str):
        self.make, self.parts = make, sentences(text)
        self.stopped = threading.Event()
        self.lock = threading.Lock()
        self.player: subprocess.Popen | None = None
        self.first = self._render(0)  # raises here if the voice can't speak, so the caller can fall back
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _render(self, i: int) -> str:
        audio, rate = self.make(self.parts[i])
        if self.stopped.is_set():
            return ""  # interrupted meanwhile, and the next reply may be using these files
        path = config.folder("voice") / f"speech{i % 2}.wav"  # one playing, one being made
        with wave.open(str(path), "wb") as w:
            w.setparams((1, 2, rate, 0, "NONE", ""))
            w.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
        return str(path)

    def _run(self) -> None:
        path = self.first
        for i in range(1, len(self.parts) + 1):
            with self.lock:
                if self.stopped.is_set():
                    return
                self.player = subprocess.Popen(["afplay", path])
            try:
                path = self._render(i) if i < len(self.parts) else ""
            except Exception as e:  # skip a sentence it can't say, keep the rest
                print(f"[voice] {type(e).__name__}: {e}")
                path = ""
            self.player.wait()
            if not path:
                return

    def poll(self) -> int | None:
        return None if self.thread.is_alive() else 0

    def kill(self) -> None:
        with self.lock:
            self.stopped.set()
            if self.player:
                self.player.kill()

    def wait(self) -> None:
        # After kill(), don't hold up the conversation for a sentence that's still being made.
        self.thread.join(0.2 if self.stopped.is_set() else None)


class LocalVoice:
    def __init__(self):
        self.engine = None

    def prepare(self) -> None:
        """Download the voice if needed (about 330 MB, once) and load it."""
        paths = {name: _download(name, digest) for name, digest in FILES.items()}
        styles = config.folder("voice") / "voices.npz"
        np.savez(styles, **{v["id"]: np.fromfile(paths[f"voices/{v['id']}.bin"], np.float32).reshape(-1, 1, 256)
                            for v in VOICES})
        from kokoro_onnx import Kokoro
        engine = Kokoro(str(paths["onnx/model.onnx"]), str(styles))
        engine.create("Ready.", VOICES[0]["id"], lang="en-gb")  # the first line is slow, so get it over with
        self.engine = engine

    def start(self, text: str, voice: str) -> Playback:
        return Playback(lambda s: self.engine.create(s, voice, lang="en-gb"), text)
