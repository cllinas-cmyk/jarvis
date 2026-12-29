"""Microphone, wake word and speech-to-text, all on this Mac. speech.py does the talking."""
from collections import deque
from collections.abc import Callable
import queue
import re
import subprocess
import threading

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
        subprocess.Popen(["afplay", "/System/Library/Sounds/Pop.aiff"])

    def listen(self) -> str:
        """Hear one request. Audio since the last call is kept, so you needn't pause."""
        self.vad.reset_states()
        audio = record(self._next_frame, lambda f: self.vad.predict(f, 640))
        if audio is None:
            return ""
        segments, _ = self.whisper.transcribe(audio.astype(np.float32) / 32768, language="en", vad_filter=True)
        return " ".join(s.text.strip() for s in segments).strip()

    def say(self, text: str) -> bool:
        """Speak. Returns True if interrupted by "Hey Jarvis" (or the Talk button)."""
        self._flush()
        self.wake.reset()
        talking = self.speech.start(text)
        self._flush()
        try:
            while talking.poll() is None:
                if self.talk.is_set() or self._woken(self._next_frame()):
                    self.talk.clear()
                    return True
            self._flush()  # don't listen to our own voice
            return False
        finally:
            talking.kill()
            talking.wait()

    def confirm(self, question: str) -> bool:
        for prompt in (question, "Sorry, was that a yes or a no?"):
            self.say(prompt)
            answer = parse_yes_no(self.listen())
            if answer is not None:
                return answer
        return False
