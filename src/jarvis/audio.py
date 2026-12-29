"""Microphone, wake word and speech-to-text, all on this Mac. speech.py does the talking."""
from collections import deque
from collections.abc import Callable
import queue
import re
import subprocess
import threading
import time

import numpy as np

from . import config

RATE = 16000
FRAME = 1280                      # 80 ms, the size openWakeWord expects
FRAMES_PER_SECOND = RATE / FRAME
YES = {"yes", "yeah", "yep", "yup", "sure", "ok", "okay", "correct", "confirm"}
NO = {"no", "nope", "nah", "not", "don't", "dont", "cancel", "stop", "wait", "never", "wrong"}


class Cancelled(Exception):
    """Something on screen made it pointless to keep listening."""


def parse_yes_no(text: str) -> bool | None:
    words = set(re.findall(r"[a-z']+", text.lower().replace("’", "'")))
    if words & NO:
        return False
    return True if words & YES else None


def record(next_frame: Callable[[], np.ndarray], speech_score: Callable[[np.ndarray], float],
           start_timeout: float = 6, end_silence: float = 1.2, max_length: float = 45) -> np.ndarray | None:
    """Collect one spoken request. Returns None if nobody speaks."""
    kept: deque = deque(maxlen=6)  # half a second from before speech starts
    waited = 0
    while True:
        frame = next_frame()
        kept.append(frame)
        waited += 1
        if speech_score(frame) > 0.5:
            break
        if waited > start_timeout * FRAMES_PER_SECOND:
            return None
    frames, quiet = list(kept), 0
    while quiet < end_silence * FRAMES_PER_SECOND and len(frames) < max_length * FRAMES_PER_SECOND:
        frame = next_frame()
        frames.append(frame)
        quiet = 0 if speech_score(frame) > 0.35 else quiet + 1
    return np.concatenate(frames)


STOP = re.compile(r"\b(stop|enough|quiet|shut up|never ?mind|cancel|pause)\b")   # go quiet
LISTEN = re.compile(r"\b(jarvis|wait|hold on|hang on|excuse me)\b")            # go quiet and hear me out
FLOOR = 350  # quieter than this is just the room


class Ears:
    """Notices the user cutting in while Jarvis thinks or talks. Gives "wake", "stop" or "".

    Jarvis's own voice also reaches the microphone. So besides the wake word, this picks out moments clearly louder than
    the last few seconds, and checks those for a word like "stop".
    """

    def __init__(self, woken: Callable[[np.ndarray], bool], transcribe: Callable[[np.ndarray], str], saying: str = ""):
        self.woken, self.transcribe, self.saying = woken, transcribe, self._plain(saying)
        self.recent: deque = deque(maxlen=40)  # (frame, loudness), about three seconds
        self.burst: list = []
        self.limit = 0.0

    @staticmethod
    def _plain(text: str) -> str:
        return " ".join(re.findall(r"[a-z']+", text.lower()))

    def hear(self, frame: np.ndarray) -> str:
        if self.woken(frame):
            return "wake"
        level = float(np.sqrt(np.mean(frame.astype(np.float32) ** 2)))
        if not self.burst:
            self.limit = max(FLOOR, 1.6 * max((l for _, l in self.recent), default=0))
            if level > self.limit and len(self.recent) >= 12:
                self.burst = [*list(self.recent)[-4:], (frame, level)]
            else:
                self.recent.append((frame, level))
            return ""
        self.burst.append((frame, level))
        if any(l > self.limit * 0.6 for _, l in self.burst[-4:]) and len(self.burst) < 28:
            return ""
        burst, self.burst = self.burst, []
        self.recent.extend(burst)  # so the same loudness doesn't set this off again
        if sum(l > self.limit for _, l in burst) < 2:
            return ""  # a click or a bump
        heard = self._plain(self.transcribe(np.concatenate([f for f, _ in burst])))
        if not heard or (" " in heard and f" {heard} " in f" {self.saying} "):  # nothing, or an echo
            return ""
        return "stop" if STOP.search(heard) else "wake" if LISTEN.search(heard) else ""


DEAF = 10 * RATE // FRAME  # ten seconds


class Voice:
    def __init__(self, speech, deaf=lambda silent: None):
        self.speech = speech
        self.deaf = deaf        # told when the microphone goes dead silent, and when it comes back
        self.zeros = 0
        from faster_whisper import WhisperModel
        from openwakeword.model import Model
        from openwakeword.utils import download_models
        from openwakeword.vad import VAD
        import sounddevice as sd

        download_models(["hey_jarvis_v0.1"])  # does nothing once downloaded
        self.wake = Model(wakeword_models=["hey_jarvis_v0.1"], inference_framework="onnx")
        self.vad = VAD()
        self.whisper = WhisperModel(config.WHISPER_MODEL, device="cpu", compute_type="int8")
        self.frames: queue.Queue = queue.Queue()
        self.cancel = threading.Event()   # stop listening or talking right now
        self.talk = threading.Event()     # the Talk button: same as saying "Hey Jarvis"
        self.muted = threading.Event()
        self.mic = sd.RawInputStream(samplerate=RATE, blocksize=FRAME, channels=1, dtype="int16", callback=self._heard)
        self.mic.start()

    def _heard(self, data, *_) -> None:
        frame = np.frombuffer(bytes(data), np.int16)
        # A blocked microphone on macOS doesn't fail. It sends perfect zeros, which a real room never does.
        if frame.any():
            if self.zeros >= DEAF:
                self.deaf(False)
            self.zeros = 0
        else:
            self.zeros += 1
            if self.zeros == DEAF:
                self.deaf(True)
        self.frames.put(np.zeros_like(frame) if self.muted.is_set() else frame)

    def _next_frame(self) -> np.ndarray:
        if self.cancel.is_set():
            raise Cancelled
        try:
            return self.frames.get(timeout=5)
        except queue.Empty:
            raise RuntimeError("The microphone stopped sending audio.") from None

    def _flush(self) -> None:
        while not self.frames.empty():
            self.frames.get_nowait()

    def _woken(self, frame: np.ndarray) -> bool:
        return max(self.wake.predict(frame).values()) >= config.WAKE_THRESHOLD

    def wait_for_wake_word(self) -> None:
        self.cancel.clear()
        self.talk.clear()
        self._flush()
        self.wake.reset()
        while not self.talk.is_set() and not self._woken(self._next_frame()):
            pass
        self.talk.clear()
        self.pop()

    def pop(self) -> None:
        subprocess.Popen(["afplay", "/System/Library/Sounds/Pop.aiff"])

    def _transcribe(self, audio: np.ndarray) -> str:
        segments, _ = self.whisper.transcribe(audio.astype(np.float32) / 32768, language="en", vad_filter=True)
        return " ".join(s.text.strip() for s in segments).strip()

    def _cutting_in(self, audio: np.ndarray) -> str:
        """Transcribe a word or two said over Jarvis. Too short for the usual filter, so it gets a hint instead."""
        segments, _ = self.whisper.transcribe(audio.astype(np.float32) / 32768, language="en", initial_prompt="Jarvis, stop. Stop! Wait.")
        return " ".join(s.text for s in segments if s.no_speech_prob < 0.6)

    def watch(self, done: Callable[[], bool], busy: Callable[[], bool]) -> str:
        """While Jarvis thinks: "wake" or "stop" if the user cuts in, "" once it's done. Holds off while a question is up."""
        self.talk.clear()
        self._flush()
        self.wake.reset()
        ears = Ears(self._woken, self._cutting_in)
        while not done():
            if busy():
                time.sleep(0.1)
                continue
            if self.talk.is_set():
                self.talk.clear()
                return "wake"
            try:
                frame = self.frames.get(timeout=5)
            except queue.Empty:
                raise RuntimeError("The microphone stopped sending audio.") from None
            if not busy() and (cut_in := ears.hear(frame)):
                return cut_in
        return ""

    def listen(self) -> str:
        """Hear one request. Audio since the last call is kept, so you needn't pause."""
        self.vad.reset_states()
        audio = record(self._next_frame, lambda f: self.vad.predict(f, 640))
        if audio is None:
            return ""
        return self._transcribe(audio)

    def say(self, text: str) -> str:
        """Speak. Returns "wake" or "stop" if the user cut in, by voice or by clicking, and "" if not."""
        self._flush()
        self.wake.reset()
        talking = self.speech.start(text)
        self._flush()
        ears = Ears(self._woken, self._cutting_in, text)
        try:
            while talking.poll() is None:
                if self.talk.is_set():
                    self.talk.clear()
                    return "wake"
                if cut_in := ears.hear(self._next_frame()):
                    return cut_in
            self._flush()  # don't listen to our own voice
            return ""
        finally:
            talking.kill()
            talking.wait()

    def confirm(self, question: str) -> bool:
        for prompt in (question, "Sorry, was that a yes or a no?"):
            if self.say(prompt) == "stop":
                return False
            answer = parse_yes_no(self.listen())
            if answer is not None:
                return answer
        return False
