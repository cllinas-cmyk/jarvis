from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import threading

import pytest

from jarvis import config, speech


@pytest.fixture
def eleven(tmp_path, monkeypatch):
    """A local stand-in for ElevenLabs, plus a record of what the Mac was told to play."""
    class Server(BaseHTTPRequestHandler):
        status, body, seen = 200, b"mp3!", []

        def log_message(self, *_): pass

        def answer(self):
            data = self.rfile.read(int(self.headers.get("content-length") or 0))
            Server.seen.append((self.command, self.path, self.headers["xi-api-key"], json.loads(data) if data else None))
            body = json.dumps({"voices": [{"voice_id": "v9", "name": "Mine"}]}).encode() if self.command == "GET" else Server.body
            self.send_response(200 if self.command == "GET" else Server.status)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        do_GET = do_POST = answer
    Server.seen = []
    server = HTTPServer(("127.0.0.1", 0), Server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(config, "HOME", tmp_path / "home")
    monkeypatch.setattr(speech, "API", f"http://127.0.0.1:{server.server_port}")
    played = []

    class Player:
        def __init__(self, command, stdin=None):
            played.append(command[0])
            self.stdin = type("In", (), {"write": lambda s, b: played.append(b.decode()), "close": lambda s: None})()
    monkeypatch.setattr(speech.subprocess, "Popen", Player)
    yield Server, played
    server.shutdown()


def test_no_key_uses_the_mac(eleven):
    server, played = eleven
    s = speech.Speech()
    s.start("hello")  # the free voice isn't downloaded yet
    assert played == ["say", "hello"] and server.seen == []
    assert s.settings["voice"]["id"] == "bm_lewis" and speech.ELEVEN not in s.voices


def test_elevenlabs_speaks_and_key_stays_private(eleven):
    server, played = eleven
    s = speech.Speech()
    s.save(key=" secret ")
    s.start("hello")
    method, path, key, body = server.seen[0]
    assert key == "secret" and body == {"text": "hello", "model_id": speech.MODEL} and speech.ELEVEN["id"] in path
    assert played == ["afplay"] and (config.HOME / "speech.mp3").read_bytes() == b"mp3!"
    assert "secret" not in json.dumps(s.snapshot()) and s.path.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("status,detail,words,retries", [
    (401, {"status": "invalid_api_key"}, "didn't accept", False), (402, {"status": "payment_required"}, "paid plan", False),
    (401, {"status": "quota_exceeded"}, "out of credits", False), (401, {"status": "missing_permissions"}, "Text to Speech", False),
    (500, "oops", "error 500", True)])
def test_failure_falls_back_to_the_mac(eleven, status, detail, words, retries):
    server, played = eleven
    server.status, server.body = status, json.dumps({"detail": detail}).encode()
    changes = []
    s = speech.Speech(lambda: changes.append(1))
    s.save(key="k")
    s.start("one")
    assert played == ["say", "one"] and words in s.error and changes
    s.start("two")
    assert len(server.seen) == (2 if retries else 1)  # don't keep asking when it can't work
    server.status, server.body = 200, b"ok"
    s.save(key="better")
    s.start("three")
    assert played[-1] == "afplay" and not s.error


def test_offline_falls_back(eleven, monkeypatch):
    monkeypatch.setattr(speech, "API", "http://127.0.0.1:9")
    s = speech.Speech()
    s.save(key="k")
    s.start("hi")
    assert eleven[1] == ["say", "hi"] and "reach" in s.error


def test_choosing_a_voice_is_remembered(eleven):
    s = speech.Speech()
    s.save(key="k")
    s.load_voices()
    s.save(voice_id="v9")
    assert speech.Speech().settings["voice"] == {"id": "v9", "name": "Mine (ElevenLabs)"}
    s.save(key="")
    assert s.settings["voice"] == speech.FREE[0] and not s.uses_eleven
