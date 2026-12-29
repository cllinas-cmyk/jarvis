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


def ears(says, saying="", wake=None):
    calls = []
    e = audio.Ears(lambda f: wake is not None and int(f[0]) == wake, lambda a: calls.append(len(a)) or says, saying)

    def play(*levels):
        for level in levels:
            if cut := e.hear(np.full(audio.FRAME, level, np.int16)):
                return cut
        return ""
    return play, calls


@pytest.mark.parametrize("says, want", [("Stop!", "stop"), ("Jarvis, stop.", "stop"), ("Never mind", "stop"), ("Wait, hold on", "wake"),
                                        ("Jarvis?", "wake"), ("want some pasta", ""), ("", ""), ("unstoppable", "")])
def test_cutting_in(says, want):
    play, calls = ears(says)
    assert play(*[500] * 20, *[3000] * 5, *[400] * 10) == want and len(calls) == 1


def test_his_own_voice_does_not_cut_him_off():
    play, calls = ears("stop and wait", saying="You can stop and wait here.")
    assert play(*[500, 700, 300] * 20) == "" and not calls            # nothing stands out
    assert play(*[3000] * 5, *[400] * 10) == "" and len(calls) == 1   # loud, but it's what he's saying
    assert play(*[3000] * 5, *[400] * 10) == "" and len(calls) == 1   # and the same loudness isn't checked twice
    play, calls = ears("stop")
    assert play(*[500] * 20, 9000, *[400] * 10) == "" and not calls   # a click
    assert ears("", wake=77)[0](500, 77) == "wake"


def test_watching_while_he_thinks():
    import queue
    import threading
    v = audio.Voice.__new__(audio.Voice)
    v.frames, v.talk, v.muted = queue.Queue(), threading.Event(), threading.Event()
    v.wake = type("W", (), {"reset": lambda s: None, "predict": lambda s, f: {"x": float(f[0] == 77)}})()
    looks = []

    def done(after, frame=None, click=False):
        def check():
            looks.append(1)
            v.frames.put(np.full(audio.FRAME, frame if len(looks) == 3 and frame else 5, np.int16))
            if click and len(looks) == 3:
                v.talk.set()
            return len(looks) > after
        looks.clear()
        return check
    assert v.watch(done(10), lambda: False) == ""
    assert v.watch(done(50, frame=77), lambda: False) == "wake"
    assert v.watch(done(50, click=True), lambda: False) == "wake"
    v._flush = lambda: None
    assert v.watch(done(3, frame=77), lambda: True) == ""  # a question is up, so its own listener hears this
