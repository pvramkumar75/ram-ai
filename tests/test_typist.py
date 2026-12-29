"""What RAM AI types on the screen while it works. Nothing here is shown to anyone: the one real window is off the screen."""
import time
from types import SimpleNamespace

import pytest

from ramai import typist as T
from ramai.typist import Page, Typist, about, place, step, tidy, to_you


def make(monkeypatch, schedule=None, voice=False, **settings):
    t = Typist(SimpleNamespace(
        settings=settings, mic_off=lambda: False, pointer=None, dock=None, wake=SimpleNamespace(hands_free=voice),
        db=SimpleNamespace(one=lambda *a: {"kind": "approval", "tool": "send_email"}),
        approvals=SimpleNamespace(voice_allowed=lambda row: True),
        orchestrator=SimpleNamespace(running={"t": (None, SimpleNamespace(schedule=schedule))})))
    monkeypatch.setattr(t, "_wake", lambda: None)      # no window
    return t


# ------------------------------------------------------------------ the words
def test_only_words_meant_for_a_person_are_typed():
    assert to_you("**I'll open Outlook** and look at [today's mails](x).") == "I'll open Outlook and look at today's mails."
    assert to_you("Now call outlook_read_many with the ids") == ""
    assert to_you('{"ids": [1]}') == "" and to_you("Read 00000000AB12CD34EF56AB12 next") == ""
    assert tidy("\n| a | b |\n- First thing.\nSecond") == "First thing."
    long = tidy("One short sentence that is complete here. " + "word " * 60)
    assert long == "One short sentence that is complete here."
    assert len(tidy("word " * 100)) <= T.LONGEST + 1


def test_steps_read_like_a_person_and_never_show_what_is_typed():
    assert step("outlook_read_many", {"ids": ["a", "b", "c"]}) == "Reading 3 mails"
    assert step("open_url", {"url": "https://www.example.com/a?token=1"}) == "Opening example.com"
    assert step("read_file", {"path": "C:\\Users\\X\\Documents\\rates.xlsx"}) == "Reading rates.xlsx"
    assert step("type_text", {"text": "my secret"}) == step("ui_type", {"name": "Password", "text": "x"}) == "Typing"
    assert step("need_tools", {}) == step("unknown_tool", {}) == "" == step("hotkey", {"keys": 5})


def test_a_task_from_start_to_end(monkeypatch):
    t = make(monkeypatch)
    t.event("t", "task_created", None, {"instruction": "open Outlook and check my mails"})
    assert t.main == "On it: open Outlook and check my mails"
    t.event("t", "thought", None, {"text": "Need the remaining 9. ids: AB12CD", "secs": 2.0, "say": ""})
    assert t.main.startswith("On it")                                     # the model's working notes are never typed
    t.event("t", "thought", None, {"text": "x", "secs": 2.0, "say": "I'll read the newest five."})
    t.event("t", "tool_call", "outlook_read_many", {"args": {"ids": [1, 2]}})
    assert (t.main, t.sub) == ("I'll read the newest five.", "Reading 2 mails…")
    t.event("t", "thought", None, {"text": "The PC is locked, so apps cannot be used."})
    assert t.main.startswith("The PC is locked") and t.sub == ""
    t.event("t", "task_completed", None, {"result": "You've got 3 new mails, and one needs a reply.\n\n| a | b |"})
    assert t.main == "You've got 3 new mails, and one needs a reply." and 5 < t.until - time.monotonic() < 21


def test_a_question_stays_until_it_is_answered(monkeypatch):
    t = make(monkeypatch, voice=True)
    t.event("t", "approval_requested", "send_email", {"id": "a", "summary": "SEND EMAIL\nTo: demo@example.com\nSubject: Rates"})
    assert t.main == "May I send this mail to demo@example.com?" and "confirm" in t.sub and t.until - time.monotonic() > 500
    t.event("t", "approval_approved", "send_email", {"id": "a", "answer": None})
    assert t.main == "Thanks, going ahead." and not t.asking
    t.event("t", "question_requested", "ask_user", {"id": "b", "summary": "Which Ravi do you mean?"})
    t.doing("Reading 2 mails")                                            # it went on: the question is over
    assert t.main == "Reading 2 mails…" and not t.asking


def test_a_scheduled_job_only_speaks_up_when_it_needs_you(monkeypatch):
    t = make(monkeypatch, schedule={"id": "s"})
    for ev, data in (("task_created", {"instruction": "[Scheduled: x] do it"}), ("tool_call", {"args": {"name": "Outlook"}}), ("task_completed", {"result": "Done."})):
        t.event("t", ev, "launch_app", data)
    assert t.main == t.sub == ""
    t.event("t", "approval_requested", "send_email", {"id": "a", "summary": "To: demo@example.com"})
    assert t.main == "May I send this mail to demo@example.com?"
    t.event("t", "approval_approved", "send_email", {"id": "a"})
    assert t.main == ""


def test_switched_off_or_unreadable_script_types_nothing(monkeypatch):
    t = make(monkeypatch, type_on_screen=False)
    t.event("t", "task_created", None, {"instruction": "hello"})
    assert t.main == "" and not t.on()
    t = make(monkeypatch)
    t.say("\u0928\u092e\u0938\u094d\u0924\u0947")
    assert t.main == ""


def test_what_an_approval_is_about():
    assert about("SEND WHATSAPP MESSAGE\nTo chat: Demo Chat (you asked for: demo)\nText: hi") == "Demo Chat"
    assert about("nothing named here") == ""


# ------------------------------------------------------------------ the panel
def test_the_panel_keeps_its_size_while_the_letters_appear():
    p = Page("I'll open Outlook and look at the mails that came in today, newest first, and tell you which need a reply.", "Reading 5 mails…")
    assert 1 < len(p.lines) <= 4 and p.size[0] <= 720
    a, b, c = p.frame(1, True), p.frame(p.letters // 2, True), p.frame(p.letters)
    assert a.size == b.size == c.size == p.size and a.tobytes() != b.tobytes() != c.tobytes()
    assert Page("x" * 400, "").size[0] <= 720


def test_it_moves_to_the_top_when_the_work_is_at_the_bottom():
    area, size = (0, 0, 1920, 1008), (600, 90)
    low, high = place(size, area, []), place(size, area, [(900, 860, 1000, 960)])
    assert low == (660, 862) and high == (660, 52)
    assert place(size, area, [(0, 0, 1920, 1008)]) == low


def test_the_real_window_takes_no_clicks_no_focus_and_is_not_captured(monkeypatch):
    import ctypes

    u32 = ctypes.WinDLL("user32")
    u32.GetForegroundWindow.restype = ctypes.c_void_p
    t = Typist(None)
    monkeypatch.setattr(T, "place", lambda *a, **k: (-9000, -9000))        # off the screen: nobody sees the test
    monkeypatch.setattr(t, "own_window", lambda: False)
    t.say("Testing, off the screen.")
    end = time.time() + 8
    while not t.visible and time.time() < end and t.enabled:
        time.sleep(0.05)
    if not t.enabled:
        pytest.skip("no desktop to draw on")
    h, how = ctypes.c_void_p(t.hwnd), ctypes.c_uint(0)
    assert t.visible and u32.IsWindowVisible(h) and u32.GetForegroundWindow() != t.hwnd
    assert u32.GetWindowLongW(h, -20) & 0x080000A8 == 0x080000A8            # click-through, topmost, tool window, never active
    assert u32.GetWindowDisplayAffinity(h, ctypes.byref(how)) and how.value == 0x11
    t.clear()
    end = time.time() + 5
    while t.visible and time.time() < end:
        time.sleep(0.05)
    assert not t.visible
