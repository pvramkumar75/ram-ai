"""Wake word ("Hey RAM AI"): which recognitions count, and that it never competes with hands-free for the microphone."""
import asyncio
import sys
import time

import pytest

from ramai.wake import WakeWord, is_wake, variants


class FakeSettings(dict):
    def get(self, k, d=None):
        return super().get(k, d)


def test_phrase_variants_cover_how_windows_writes_it():
    v = variants("Hey RAM AI")
    assert "hey ram ai" in v and "hey ramai" in v and "ok ram ai" in v


@pytest.mark.parametrize("text,conf,raw,ok", [
    ("Hey RAM AI", 0, 0.9, True),
    ("hey ramai", 1, 0.7, True),
    ("hey ram ai", 2, 0.23, True),      # "Low" is normal for an Indian voice on the US recognizer
    ("hey ram ai", 2, 0.1, False),      # very faint: only a second time counts
    ("hey ram ai", 3, 0.9, False),      # rejected by Windows
    ("hello", 0, 0.95, False),          # a decoy phrase
    ("hey man", 0, 0.95, False),
])
def test_which_hearings_count(text, conf, raw, ok):
    assert is_wake(text, "hey ram ai", conf, raw) is ok


def test_off_by_default_paused_for_hands_free_and_cooldown():
    woke = []
    s = FakeSettings()
    w = WakeWord(s, lambda: woke.append(1))
    assert not w.fire("hey ram ai", 0, 0.9)          # switched off in Settings
    s["wake_word"] = True
    assert w.fire("hey ram ai", 0, 0.9) and woke == [1]
    assert not w.fire("hey ram ai", 0, 0.9)          # once is enough: no double start
    w.heard_at = 0
    w.set_hands_free(True)
    assert not w.wanted and not w.fire("hey ram ai", 0, 0.9)
    w.set_hands_free(False)
    assert w.fire("hey ram ai", 0, 0.9) and woke == [1, 1]


def test_custom_phrase():
    s = FakeSettings(wake_word=True, wake_phrase="Hey Jarvis")
    w = WakeWord(s, lambda: None)
    assert w.phrase == "hey jarvis"
    assert w.fire("hey jarvis", 0, 0.9) and not is_wake("hey ram ai", w.phrase, 0, 0.9)


@pytest.mark.skipif(sys.platform != "win32", reason="VoiceKey lives with the Windows hotkeys")
def test_wake_signal_tells_the_window_to_switch_on_only():
    from ramai.app import VoiceKey

    k = VoiceKey()
    k.press()
    assert asyncio.run(k.wait(-1))["wake"] is False
    k.wake()
    r = asyncio.run(k.wait(-1))
    assert r["pressed"] and r["wake"] is True


def test_a_silent_hang_becomes_a_message(monkeypatch):
    from ramai import wake

    monkeypatch.setattr(wake, "START_WAIT", 0.05)
    with pytest.raises(RuntimeError, match="did not answer when asked to open the microphone"):
        asyncio.run(wake._within(asyncio.sleep(30), "open the microphone"))
    assert asyncio.run(wake._within(asyncio.sleep(0, "ok"), "x")) == "ok"


def test_any_greeting_or_the_name_alone():
    v = variants("hi alexa")
    assert {"hi alexa", "hey alexa", "ok alexa", "alexa"} <= set(v)
    assert is_wake("Hey Alexa", "hi alexa", 1, 0.6) and is_wake("alexa", "hi alexa", 0, 0.8)
    assert "ram" not in variants("hey ram")                  # an everyday word never counts by itself


def test_keeps_what_it_heard_and_why_it_did_not_wake():
    w = WakeWord(FakeSettings(wake_word=True, wake_phrase="hi alexa"), lambda: None)
    for t, c, r in (("hello", 0, 0.9), ("hi alexa", 2, 0.04), ("", 3, 0.0), ("hi alexa", 0, 0.9)):
        w.fire(t, c, r)
    assert [h["result"] for h in w.status()["heard"]] == ["other", "unclear", "woke"]
    assert w.status()["sound_ago"] is None


@pytest.mark.skipif(sys.platform != "win32", reason="VoiceKey lives with the Windows hotkeys")
def test_a_press_starts_voice_only_once():
    from ramai.app import VoiceKey

    k = VoiceKey()
    k.wake()
    assert asyncio.run(k.wait(-1))["pressed"] is True         # the window it opened
    assert asyncio.run(k.wait(-1))["pressed"] is False        # the same window reloaded


# What Windows really scored on 19 Dec, for someone speaking clearly: (seconds, text, level, score)
REAL = [(2, "alexa", 2, .01), (6, "hi alexa", 2, .23), (7, "hey alexa", 2, .20), (9, "hi alexa", 2, .03), (11, "alexa", 2, .28), (31, "alexa", 2, .23),
        (37, "hi alexa", 1, .33), (42, "hi alexa", 1, .38), (48, "hi alexa", 2, .05), (52, "hi alexa", 2, .13)]


def replay(monkeypatch, seq, **settings):
    from ramai import wake

    clock = [0.0]
    monkeypatch.setattr(wake.time, "monotonic", lambda: 1000 + clock[0])
    w = WakeWord(FakeSettings(wake_word=True, wake_phrase="hi alexa", **settings), lambda: None)
    for t, text, level, score in seq:
        clock[0] = t
        w.fire(text, level, score)
    return [h["result"] for h in w.heard]


def test_a_clear_indian_voice_wakes_it(monkeypatch):
    r = replay(monkeypatch, REAL)
    assert r.count("woke") >= 7 and r[1] == "woke"           # the first proper try is enough
    assert replay(monkeypatch, REAL[-2:]) == ["unclear", "woke"]        # two faint ones, 4 seconds apart


def test_stray_faint_hearings_do_not_wake_it(monkeypatch):
    assert "woke" not in replay(monkeypatch, [(0, "hi alexa", 2, .13), (30, "hi alexa", 2, .13)])     # far apart
    assert "woke" not in replay(monkeypatch, [(0, "hi alexa", 2, .03), (3, "alexa", 2, .04)])         # next to nothing
    assert "woke" not in replay(monkeypatch, [(0, "hi alexa", 2, .13), (3, "hello", 0, .9)])
    strict = replay(monkeypatch, REAL, wake_strict=True)
    assert strict.count("woke") == 2


def test_a_dead_microphone_is_told_from_a_quiet_room():
    from ramai.mic import Silence

    q = Silence(limit=20)
    assert q.check((0.0, False), 0) == "" and q.check((0.0, False), 19) == ""
    assert "Reconnecting" in q.check((0.0, False), 21)
    assert q.check((0.001, False), 22) == "" and q.check((0.0, True), 23) == ""          # any noise starts the count again
    assert "muted" in q.check((0.0, True), 44)
    assert q.check(None, 45) == "" and q.check((0.0, False), 50) == ""                  # Windows did not say: no alarm


def test_the_mute_switch_is_only_ever_read():
    from pathlib import Path

    import ramai.mic as m

    src = Path(m.__file__).read_text(encoding="utf-8")
    assert ".SetMute(" not in src and ".SetMaster" not in src
    order = [src.index(f'"{n}"') for n in ("GetChannelVolumeLevelScalar", "SetMute", "GetMute")]
    assert order == sorted(order)


def test_a_stop_call_that_hangs_does_not_end_the_wake_phrase(monkeypatch):
    """19 Dec: Windows' stop call never returned, so after one hands-free session the phrase was dead and no error was shown."""
    import threading
    import time

    from ramai import wake

    monkeypatch.setattr(wake, "STOP_WAIT", 0.05)
    monkeypatch.setattr(wake.ear, "available", lambda: False)
    calls, again = [], threading.Event()

    async def session(self, turn):
        calls.append(1)
        if len(calls) > 1:
            again.set()
        self.running = True
        try:
            while self.wanted and not self._stop.is_set():
                await asyncio.sleep(0.01)
        finally:
            self.running = False
            try:
                await wake._within(asyncio.sleep(3600), "stop listening", wake.STOP_WAIT)
            except RuntimeError:
                pass

    monkeypatch.setattr(wake.WakeWord, "_session", session)
    w = WakeWord(FakeSettings(wake_word=True), lambda: None)
    w.start()
    time.sleep(0.1)
    w.set_hands_free(True)
    time.sleep(0.3)
    assert not w.running
    w.set_hands_free(False)
    assert again.wait(3)                       # listening again
    w.stop(wait=3)
    assert not w._thread.is_alive()


async def test_a_windows_call_that_ignores_cancel_cannot_freeze_the_listener():
    """19 Dec 22:12 to 20 Dec 08:29: the time limit cancelled the stuck call and then waited for that cancel for ten hours."""
    import time

    from ramai import wake

    async def stuck():               # how the winrt package waits: the first cancel only asks Windows, the second gives up
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            await asyncio.sleep(3600)

    t = time.monotonic()
    try:
        await wake._within(stuck(), "stop listening", 0.05)
        raise AssertionError("no error")
    except RuntimeError as e:
        assert "did not answer" in str(e)
    assert time.monotonic() - t < 3
    assert not [x for x in asyncio.all_tasks() if x is not asyncio.current_task()]       # or asyncio.run would wait for it


def test_a_frozen_listening_thread_is_replaced(monkeypatch):
    import threading
    import time

    from ramai import wake

    monkeypatch.setattr(wake, "GUARD_EVERY", 0.05)
    monkeypatch.setattr(wake, "FROZEN", 0.2)
    monkeypatch.setattr(wake.ear, "available", lambda: False)
    release, second, turns = threading.Event(), threading.Event(), []

    async def session(self, turn):
        turns.append(turn)
        self.running = True
        if len(turns) == 1:
            release.wait(10)         # a blocking Windows call: not even a time limit inside the loop can end it
            return
        second.set()
        while self._mine(turn):
            await asyncio.sleep(0.01)

    monkeypatch.setattr(wake.WakeWord, "_session", session)
    w = WakeWord(FakeSettings(wake_word=True), lambda: None)
    w.start()
    assert second.wait(5) and turns == [1, 2]
    assert any("froze" in what for _, what in w.status()["log"])
    release.set()                    # the old one comes back: it must leave without touching the new one
    time.sleep(0.2)
    assert w.running and w.turn == 2
    w.stop(wait=3)


# ---- RAM AI's own hold on the microphone
class FakeMic:
    opened = closed = 0
    script: list = []

    def __init__(self):
        FakeMic.opened += 1

    def read(self):
        return FakeMic.script.pop(0) if FakeMic.script else b"\1\0" * 800

    def close(self):
        FakeMic.closed += 1


def own_listener(monkeypatch, heard):
    """heard: what the recogniser makes of each stretch of sound, in order."""
    from types import SimpleNamespace as NS

    from ramai import wake

    FakeMic.opened = FakeMic.closed = 0
    FakeMic.script = []
    woke = []

    class Words:
        rebuilt = 0

        def __init__(self, *_a):
            pass

        def hear(self, _pcm):
            return heard.pop(0) if heard else None

    monkeypatch.setattr(wake.ear, "available", lambda: True)
    monkeypatch.setattr(wake.ear, "Microphone", FakeMic)
    monkeypatch.setattr(wake.ear, "Phrases", Words)
    monkeypatch.setattr(wake.ear, "Segments", lambda: NS(feed=lambda d: [(d, True)] if len(d) == 2 else []))
    monkeypatch.setattr(wake, "Mic", lambda: NS(read=lambda: (0.1, False)))
    w = WakeWord(FakeSettings(wake_word=True, wake_phrase="hi alexa"), lambda: woke.append(1))
    return w, woke


def until(what, seconds=4):
    import time

    end = time.monotonic() + seconds
    while not what() and time.monotonic() < end:
        time.sleep(0.02)
    return what()


def test_the_microphone_is_opened_once_and_kept_through_hands_free(monkeypatch):
    w, woke = own_listener(monkeypatch, [("hi alexa", 0, 0.9), ("hi alexa", 0, 0.9)])
    w.start()
    assert until(lambda: w.status()["listening"])
    w.set_hands_free(True)
    FakeMic.script.append(b"\1\0")             # speech while hands-free is on is not for the wake phrase
    assert until(lambda: not FakeMic.script) and not w.status()["listening"] and not woke
    w.set_hands_free(False)
    FakeMic.script.append(b"\1\0")
    assert until(lambda: woke) and FakeMic.opened == 1 and FakeMic.closed == 0
    w.stop(wait=3)
    assert FakeMic.closed == 1


def test_a_closed_window_cannot_keep_the_wake_phrase_off(monkeypatch):
    """The window said 'hands-free is on' and was then closed: nobody ever said it was off again."""
    from ramai import wake

    monkeypatch.setattr(wake, "LEASE", 0.2)
    w = WakeWord(FakeSettings(wake_word=True), lambda: None)
    w.set_hands_free(True)
    assert w.hands_free
    assert until(lambda: not w.hands_free, 1)


def test_unsure_hearings_need_a_second_try_and_lookalikes_never_count(monkeypatch):
    w, woke = own_listener(monkeypatch, [("relax", 0, 0.95), ("alexa", 2, 0.6), ("alexa", 2, 0.5)])
    w.start()
    for n in range(3):
        FakeMic.script.append(b"\1\0")
        assert until(lambda: not FakeMic.script)
        assert until(lambda: len(w.heard) == n + 1) and bool(woke) == (n == 2)
    assert [h["result"] for h in w.heard] == ["other", "unclear", "woke"]
    w.stop(wait=3)


def test_a_stuck_sound_service_is_said_and_not_hammered(monkeypatch):
    """20 Dec: Windows' sound service hung. Every further try to open the microphone only hung as well."""
    import threading

    from ramai import wake

    w, _woke = own_listener(monkeypatch, [])
    monkeypatch.setattr(wake, "GUARD_EVERY", 0.05)
    monkeypatch.setattr(wake, "FROZEN", 0.2)
    free, tries = threading.Event(), []

    class Hangs(FakeMic):
        def __init__(self):
            tries.append(1)
            free.wait(10)

    monkeypatch.setattr(wake.ear, "Microphone", Hangs)
    w.start()
    assert until(lambda: w.status()["stuck"])
    import time
    time.sleep(0.6)
    assert len(tries) == 1 and "Restart Windows sound" in w.error
    free.set()                                 # the service is back: the same call ends and listening goes on by itself
    assert until(lambda: w.status()["listening"]) and not w.error and len(tries) == 1
    w.stop(wait=3)


def test_speech_is_cut_out_of_a_humming_room():
    import math
    import random
    from array import array

    from ramai.ear import RATE, Segments, louder

    rnd = random.Random(1)
    hum = [rnd.gauss(0, 80) for _ in range(RATE * 6)]
    for i in range(RATE * 4, RATE * 4 + RATE * 7 // 10):          # 0.7 s of "speech" after 4 s of room
        hum[i] += 1500 * math.sin(i / 8)
    pcm = array("h", [int(x) for x in hum]).tobytes()
    seg, out = Segments(), []
    for i in range(0, len(pcm), 1600):
        out += list(seg.feed(pcm[i:i + 1600]))
    assert len(out) == 1 and out[0][1] and 1.0 < len(out[0][0]) / 2 / RATE < 1.9
    assert max(map(abs, array("h", louder(array("h", [100, -200, 150] * 400).tobytes())))) >= 11000


def test_microphone_errors_are_said_in_plain_words():
    from comtypes import COMError

    from ramai.wake import STUCK, _explain

    said = {c: _explain(COMError(c - 2**32, "x", (None, None, None, 0, None))) for c in (0x800706CC, 0x80070490, 0x80070005, 0x8889000A)}
    assert said[0x800706CC] == STUCK and "No microphone" in said[0x80070490]
    assert "blocked" in said[0x80070005] and "Another program" in said[0x8889000A]


def test_a_refused_call_rebuilds_the_recogniser_and_keeps_the_microphone(monkeypatch):
    """20 Dec, 09:10: Windows' recogniser refused one call ('Member not found'); the whole listener stopped and the microphone was reopened."""
    from ramai import ear

    built, calls = [], []

    class Flaky(ear.Phrases):
        def __init__(self, phrases, others, sounds=None):
            built.append(1)
            self.phrases, self.others, self.sounds, self.rebuilt = phrases, others, sounds, 0

        def _hear(self, pcm, limit):
            calls.append(1)
            if len(calls) == 1:
                raise OSError("Member not found")
            return ("hi alexa", 0, 0.9)

    p = Flaky(["hi alexa"], [], {"alexa": ["x"]})
    assert p.hear(b"\0\0") == ("hi alexa", 0, 0.9) and len(built) == 2 and p.rebuilt == 1 and p.sounds == {"alexa": ["x"]}


def test_ordinary_talk_that_sounds_like_the_name_does_not_wake_it():
    """23 Dec: it woke when nobody had called. Measured: talk was taken for "hi alexa" at 0.11 to 0.4, real calls score more."""
    from ramai.wake import is_call

    for text, level, score, stands_alone, woke in (
            ("hi alexa", 0, .9, True, True), ("hi alexa", 1, .5, False, True),            # "Hi Alexa, open Outlook"
            ("hi alexa", 1, .39, True, False), ("hi alexa", 1, .11, False, False), ("hi alexa", 2, .9, True, False),
            ("alexa", 0, .85, True, True), ("alexa", 0, .7, True, False),                 # the name alone has to be clearer
            ("alexa", 0, .95, False, False),                                              # ... and stand alone: "the lexicon has ..."
            ("lakshmi", 0, .95, True, False)):
        assert is_call(text, "hi alexa", level, score, stands_alone) is woke, (text, level, score, stands_alone)
    assert is_call("hi alexa", "hi alexa", 1, .5, True, strict=True) is False


def test_a_call_that_was_not_clear_counts_when_repeated(monkeypatch):
    from ramai import wake

    clock = [0.0]
    monkeypatch.setattr(wake.time, "monotonic", lambda: 1000 + clock[0])

    def said(*seq):
        w, clock[0] = WakeWord(FakeSettings(wake_word=True, wake_phrase="hi alexa"), lambda: None), 0.0
        out = []
        for t, score, stands_alone in seq:
            clock[0] = t
            out.append(w.fire("hi alexa", 2, score, stands_alone))
        return out

    assert said((0, .4, True), (4, .35, True)) == [False, True]
    assert said((0, .4, True), (20, .4, True)) == [False, False]           # too far apart
    assert said((0, .4, False), (4, .4, False)) == [False, False]          # in the middle of a conversation
    assert said((0, .1, True), (4, .1, True)) == [False, False]            # next to nothing


def test_only_a_taught_name_gets_the_new_rule(monkeypatch):
    """ "Hey RAM AI" scores lower and was not heard at all under the rule made for "Alexa"."""
    from ramai import wake

    assert wake.taught("hi alexa") and wake.taught("Hey Alexa") and not wake.taught("hey ram ai")
    made = []
    monkeypatch.setattr(wake.ear, "Phrases", lambda say, others, sounds: made.append(others))
    wake.recogniser("hi alexa"), wake.recogniser("hey ram ai")
    assert "lakshmi" in made[0] and "lakshmi" not in made[1]


@pytest.mark.parametrize("heard,times", [(("alexa", 0, 0.95), 1), (("alexa", 0, 0.6), 0), (("hi alexa", 1, 0.3), 0), (("hi alexa", 1, 0.6), 1)])
def test_the_listener_uses_the_rule_of_the_taught_name(monkeypatch, heard, times):
    w, woke = own_listener(monkeypatch, [heard])
    w.start()
    assert until(lambda: w.status()["listening"])
    FakeMic.script.append(b"xx")
    assert until(lambda: w.heard)
    time.sleep(0.05)
    assert len(woke) == times
    w.stop(wait=3)


def test_stop_listening_lets_go_of_the_microphone_and_comes_back(monkeypatch):
    w, woke = own_listener(monkeypatch, [("hi alexa", 0, 0.9), ("hi alexa", 0, 0.9)])
    w.start()
    assert until(lambda: w.status()["listening"]) and FakeMic.opened == 1
    w.settings["mic_off"] = True
    assert until(lambda: FakeMic.closed == 1) and until(lambda: not w.status()["listening"])
    FakeMic.script.append(b"xx")
    assert not until(lambda: woke, 0.5) and FakeMic.opened == 1 and w.status()["mic_off"]
    FakeMic.script.clear()
    w.settings["mic_off"] = False
    assert until(lambda: w.status()["listening"], 8) and FakeMic.opened == 2
    w.stop(wait=3)
