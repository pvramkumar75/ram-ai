"""Wake word ("Hey RAM AI"): which recognitions count, and that it never competes with hands-free for the microphone."""
import asyncio
import sys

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
    calls, again = [], threading.Event()

    async def session(self):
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
