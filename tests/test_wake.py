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
    ("hey ram ai", 2, 0.9, False),      # low confidence
    ("hey ram ai", 0, 0.3, False),      # weak raw score
    ("hello", 0, 0.95, False),          # a decoy phrase
    ("hey man", 0, 0.95, False),
])
def test_only_confident_wake_phrase_counts(text, conf, raw, ok):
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
