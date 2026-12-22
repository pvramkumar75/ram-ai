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
