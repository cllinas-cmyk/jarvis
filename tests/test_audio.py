import numpy as np
import pytest

from jarvis import audio


@pytest.mark.parametrize("text,want", [
    ("Yes, please.", True), ("Yeah", True), ("No.", False), ("Don’t do that", False),
    ("Okay, no wait", False), ("not sure", False), ("purple", None), ("", None)])
def test_yes_no(text, want):
    assert audio.parse_yes_no(text) is want


def recording(scores):
    it, current = iter(scores), [0]

    def frame():
        current[0] = next(it)
        return np.zeros(audio.FRAME, np.int16)
    return audio.record(frame, lambda _: current[0])


def test_record():
    assert len(recording([0] * 10 + [1] * 20 + [0] * 100)) == (6 + 19 + 15) * audio.FRAME
    assert recording([0] * 200) is None
    assert len(recording([1] * 1000)) == pytest.approx(45 * audio.RATE, abs=audio.FRAME)


def test_notices_a_blocked_microphone():
    import queue
    import threading
    v, told = audio.Voice.__new__(audio.Voice), []
    v.deaf, v.zeros, v.frames, v.muted = told.append, 0, queue.Queue(), threading.Event()
    silence, room = bytes(audio.FRAME * 2), b"\x01\x00" * audio.FRAME
    for _ in range(audio.DEAF + 50):
        v._heard(silence)
    v._heard(room)
    v._heard(room)
    assert told == [True, False]
