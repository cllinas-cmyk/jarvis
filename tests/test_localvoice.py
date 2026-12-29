import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import threading
import time

import numpy as np
import pytest

from jarvis import config, localvoice, speech


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "HOME", tmp_path / "home")


def test_sentences():
    assert localvoice.sentences("Hi. Lab is due at 9 a.m. on Friday. Start now?") == ["Hi.", "Lab is due at 9 a.m. on Friday.", "Start now?"]


def test_download_refuses_a_changed_file(monkeypatch):
    class Server(BaseHTTPRequestHandler):
        def log_message(self, *_): pass

        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"voice")
    server = HTTPServer(("127.0.0.1", 0), Server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(localvoice, "SOURCE", f"http://127.0.0.1:{server.server_port}/")
    with pytest.raises(ValueError):
        localvoice._download("x/a.bin", "0" * 64)
    assert list((config.HOME / "voice").iterdir()) == []
    assert localvoice._download("x/a.bin", hashlib.sha256(b"voice").hexdigest()).read_bytes() == b"voice"
    server.shutdown()


@pytest.fixture
def player(monkeypatch):
    played = []

    class Player:
        def __init__(self, command, stdin=None):
            played.append(command[0])
            self.done = threading.Event()
            self.stdin = type("In", (), {"write": lambda s, b: None, "close": lambda s: None})()
        def wait(self): self.done.wait(0.1)
        def kill(self): self.done.set()
    monkeypatch.setattr(localvoice.subprocess, "Popen", Player)
    return played


def make(text):
    if "Bad" in text:
        raise RuntimeError
    return np.zeros(100, np.float32), 24000


def test_plays_every_sentence(player):
    p = localvoice.Playback(make, "One. Two. Three.")
    assert p.poll() is None
    p.wait()
    assert p.poll() == 0 and player == ["afplay"] * 3


def test_interrupting_stops_the_rest(player):
    p = localvoice.Playback(make, "One. Two. Three.")
    time.sleep(0.05)
    p.kill()
    p.wait()
    assert p.poll() == 0 and player == ["afplay"]


def test_broken_voice_falls_back_to_the_mac(player):
    s = speech.Speech()
    s.local.engine = type("E", (), {"create": lambda self, text, *a, **k: make(text)})()
    s.start("Bad.")
    assert player == ["say"]
