"""Jarvis's speaking voice: a free one on this Mac by default, or ElevenLabs if you add a key.

If the chosen voice fails for any reason, the Mac's own voice says the line, so Jarvis never goes silent.
"""
from collections.abc import Callable
import json
import subprocess

import requests

from . import config, localvoice

API = "https://api.elevenlabs.io"
MODEL = "eleven_flash_v2_5"  # their fastest, so replies start quickly
ELEVEN = {"id": "6WwXjDDEMyNmFG95zycZ", "name": "Eldrin - Crisp British Baritone (ElevenLabs)"}
MAC = {"id": "mac", "name": "The Mac's own voice"}
FREE = [*localvoice.VOICES, MAC]
SAMPLE = "Good evening. Everything is in order, and I'm ready when you are."


class SpeechError(Exception):
    def __init__(self, message: str, lasting: bool):
        super().__init__(message)
        self.lasting = lasting  # True if trying again won't help until something changes


def _explain(response: requests.Response) -> SpeechError:
    try:
        detail = response.json().get("detail")
    except ValueError:
        detail = None
    code = json.dumps(detail).lower()
    if "quota" in code or "credit" in code:
        return SpeechError("ElevenLabs is out of credits.", True)
    if "missing_permissions" in code:
        return SpeechError("That ElevenLabs key isn't allowed to do this. Turn on Text to Speech for the key.", True)
    if response.status_code == 401:
        return SpeechError("ElevenLabs didn't accept that key.", True)
    if response.status_code in (402, 403):
        return SpeechError("Your ElevenLabs plan can't use this voice from an app. Library voices need a paid plan.", True)
    if response.status_code in (400, 404, 422):
        return SpeechError("ElevenLabs couldn't use that voice. Pick another one.", True)
    return SpeechError(f"ElevenLabs had a problem (error {response.status_code}).", False)


class Speech:
    def __init__(self, changed: Callable[[], None] = lambda: None):
        self.changed = changed  # tells the screen to update
        self.path = config.folder() / "elevenlabs.json"
        self.settings: dict = {"key": "", "voice": FREE[0]} | (json.loads(self.path.read_text()) if self.path.exists() else {})
        self.local = localvoice.LocalVoice()
        self.eleven: list[dict] = [ELEVEN]
        self.error = self.note = ""
        self.paused = False

    def snapshot(self) -> dict:
        """For the screen. Never includes the key."""
        return {"key": bool(self.settings["key"]), "voice": self.settings["voice"], "voices": self.voices,
                "online": self.uses_eleven, "note": self.note, "error": self.error}

    @property
    def voices(self) -> list[dict]:
        return FREE + (self.eleven if self.settings["key"] else [])

    @property
    def uses_eleven(self) -> bool:
        return self.settings["voice"] not in FREE

    def prepare(self) -> None:
        """Get the free voice ready in the background. The Mac's voice covers until then."""
        self.note = "Getting the free voice ready. The first time takes a few minutes."
        self.changed()
        try:
            self.local.prepare()
        except Exception as e:
            print(f"[speech] {type(e).__name__}: {e}")
            self.error = "Couldn't get the free voice. Using the Mac's voice. Reopen Jarvis to try again."
        self.note = ""
        self.changed()

    def save(self, key: str | None = None, voice_id: str | None = None) -> None:
        if key is not None:
            self.settings["key"] = key.strip()
            self.settings["voice"] = ELEVEN if key.strip() else FREE[0]
        if voice_id is not None:
            self.settings["voice"] = next(v for v in self.voices if v["id"] == voice_id)
        config.write_private(self.path, json.dumps(self.settings))
        self.error, self.paused = "", False

    def _request(self, method: str, path: str, **kw) -> requests.Response:
        try:
            response = requests.request(method, API + path, headers={"xi-api-key": self.settings["key"]},
                                        timeout=(4, 15), **kw)
        except requests.RequestException as e:
            raise SpeechError("Couldn't reach ElevenLabs.", False) from e
        if not response.ok:
            raise _explain(response)
        return response

    def load_voices(self) -> None:
        """Voices saved in the user's ElevenLabs account, to offer alongside the default."""
        if not self.settings["key"]:
            return
        try:
            found = self._request("GET", "/v2/voices", params={"page_size": 100}).json()["voices"]
        except (SpeechError, KeyError, ValueError):
            return  # a key limited to speaking can't list voices, and that's fine
        mine = [{"id": v["voice_id"], "name": (v.get("name") or "Unnamed") + " (ElevenLabs)"} for v in found]
        self.eleven = list({v["id"]: v for v in [ELEVEN, *mine]}.values())

    def _fetch(self, text: str) -> str:
        audio = self._request("POST", f"/v1/text-to-speech/{self.settings['voice']['id']}",
                              params={"output_format": "mp3_44100_128"}, json={"text": text, "model_id": MODEL})
        path = config.folder() / "speech.mp3"
        path.write_bytes(audio.content)
        return str(path)

    def start(self, text: str) -> subprocess.Popen:
        """Begin speaking and return the player, so the caller can stop it."""
        if self.uses_eleven and not self.paused:
            try:
                player = subprocess.Popen(["afplay", self._fetch(text)])
                if self.error:
                    self.error = ""
                    self.changed()
                return player
            except SpeechError as e:
                self.error, self.paused = f"{e} Using the Mac's voice for now.", e.lasting
                self.changed()
        elif self.local.engine and self.settings["voice"] in localvoice.VOICES:
            try:
                return self.local.start(text, self.settings["voice"]["id"])
            except Exception as e:
                print(f"[speech] {type(e).__name__}: {e}")
        talking = subprocess.Popen(["say", "-f", "-"], stdin=subprocess.PIPE)
        talking.stdin.write(text.encode())
        talking.stdin.close()
        return talking
