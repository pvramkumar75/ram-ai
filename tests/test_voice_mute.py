"""Mute (RAM AI stops speaking but keeps listening), the voice badge, and the one-time move to the minimise-while-working view."""
import json

from ramai.app import badge_state
from ramai.core import Settings


def test_mute_is_the_speak_replies_setting(app):
    assert app.muted() is False
    assert app.set_muted(True) is True and app.settings.get("voice_replies") is False
    assert app.voice_state()["muted"] is True
    assert app.toggle_mute() is False and app.settings.get("voice_replies") is True


def test_muting_is_written_to_the_audit_log(app):
    app.set_muted(True)
    assert any(r["event"] == "voice_muted" for r in app.db.query("SELECT event FROM audit"))


def test_voice_state_follows_hands_free(app):
    assert app.voice_state()["on"] is False
    app.wake.set_hands_free(True)
    st = app.voice_state()
    assert st["on"] is True and st["hidden"] is False and st["muted"] is False


def test_badge_only_shows_when_voice_is_on_and_the_window_is_out_of_sight():
    assert badge_state({"on": True, "muted": False, "hidden": True}) == "on"
    assert badge_state({"on": True, "muted": True, "hidden": True}) == "muted"      # muted, and still listening: it says so
    assert badge_state({"on": False, "muted": True, "hidden": True}) is None        # voice off: nothing to show
    assert badge_state({"on": True, "muted": False, "hidden": False}) is None       # the window shows it itself


def test_the_badge_says_when_it_is_not_listening():
    assert badge_state({"on": True, "mic_off": True, "hidden": True}) == "off"
    assert badge_state({"wake_word": True, "working": True, "hidden": True}) == "wake"
    assert badge_state({"wake_word": True, "working": True, "mic_off": True, "hidden": True}) == "off"
    assert badge_state({"wake_word": True, "working": False, "hidden": True}) is None        # no task: not on your screen all day


def test_stop_listening_is_kept_logged_and_told_to_the_window_at_once(app):
    import asyncio
    import time

    async def news():
        n = (await app.voice_key.wait(-1))["n"]
        waiting = asyncio.create_task(app.voice_key.wait(n, seconds=10))
        await asyncio.sleep(0.2)
        t = time.monotonic()
        assert app.toggle_mic() is True
        got = await waiting
        assert time.monotonic() - t < 1
        return got

    got = asyncio.run(news())
    assert got["mic_off"] is True and got["pressed"] is False           # the window lets go; hands-free is not toggled by it
    assert app.settings.get("mic_off") is True and app.voice_state()["mic_off"] is True
    app.settings.set("wake_word", True)
    assert app.wake.wanted is False                                     # the wake phrase is off too
    assert app.toggle_mic() is False and app.wake.wanted is True
    events = [r["event"] for r in app.db.query("SELECT event FROM audit")]
    assert events.count("listening_off") == 1 and events.count("listening_on") == 1


def test_the_badge_steps_aside_for_a_click_of_the_agent(monkeypatch):
    import ctypes

    from ramai.app import Indicator

    ind, hidden = Indicator(False), []

    class U:
        def IsWindowVisible(self, _h): return 1
        def GetWindowRect(self, _h, r):
            r._obj.left, r._obj.top, r._obj.right, r._obj.bottom = 100, 100, 200, 130
            return 1
        def ShowWindow(self, h, how): hidden.append((h, how))

    monkeypatch.setattr(ctypes, "windll", type("W", (), {"user32": U()})())
    ind.badge, ind._voice = 77, "on"
    ind.dodge(50, 50)
    assert not hidden
    ind.dodge(150, 110)
    assert hidden == [(77, 0)] and ind.q.get_nowait() == ("back", "")


def test_old_installs_move_to_the_minimised_view_once(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"work_view": "mini"}), "utf-8")
    s = Settings(path)
    assert s.get("work_view") == "hide" and s.get("view_rev") == 1
    s.set("work_view", "mini")                       # chosen again by the user: never changed again
    assert Settings(path).get("work_view") == "mini"


def test_a_chosen_side_dock_is_kept(tmp_path):
    path = tmp_path / "settings2.json"
    path.write_text(json.dumps({"work_view": "side"}), "utf-8")
    assert Settings(path).get("work_view") == "side"


def test_defaults_for_the_new_choices(app):
    s = app.settings
    assert s.get("work_view") == "hide" and s.get("always_allow_control") is True
    assert s.get("voice_natural") is True and s.get("voice_name") == ""
