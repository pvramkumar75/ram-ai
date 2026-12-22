"""'I want to see each step on the screen, as if I were doing it.' Nothing here moves the real mouse or opens a window."""
import asyncio
import subprocess
from types import SimpleNamespace as NS

import pytest

from ramai import show
from ramai.pointer import Pointer
from ramai.tools import apps


class Pointer2:
    def __init__(self):
        self.log = []

    def glide(self, x, y, label="", wait=True):
        self.log.append(("glide", x, y, label))

    def tap(self):
        self.log.append(("tap",))

    def say(self, label):
        self.log.append(("say", label))

    def press(self, x, y, double=False, button="left", label="", before=None):
        self.log.append(("press", x, y, label))
        return {"how": "mouse"}


def ctx(show_work=True, schedule=None, screen=True, busy=False):
    settings = {"show_work": show_work}
    pointer = Pointer2()
    pointer.you_are_busy = lambda: busy
    return NS(app=NS(settings=NS(get=lambda k, d=None: settings.get(k, d)), pointer=pointer, dock=None),
              scratch={"screen": screen}, stopped=lambda: False, schedule=schedule)


def test_it_is_on_by_default_and_never_for_scheduled_runs():
    assert show.on(ctx()) and not show.on(ctx(show_work=False)) and not show.on(ctx(schedule={"id": "x"}))


def test_mail_is_shown_only_while_this_task_holds_the_screen(monkeypatch):
    assert show.mail(ctx()) is not None
    assert show.mail(ctx(show_work=False)) is None
    assert show.mail(ctx(screen=False)) is None            # another task is using the screen: the mail is only read
    assert show.mail(ctx(schedule={"id": "x"})) is None
    assert show.mail(ctx(busy=True)) is None               # your hand is on the mouse: nothing opens in front of you


def test_a_step_that_cannot_be_shown_never_stops_the_work():
    m = show.Mail(ctx())

    def broken(*_a):
        raise RuntimeError("Outlook was busy")

    assert m._try(broken) is None
    m.ctx.stopped = lambda: True
    assert m._try(lambda: "ran") is None                  # a stopped task does not go on showing either


def test_work_without_a_window_says_what_it_is_doing():
    c = ctx()
    show.caption(c, "web_search")
    show.caption(c, "outlook_list_messages")              # has its own showing
    assert c.app.pointer.log == [("say", "Searching the web")]


def test_the_mouse_clicks_the_taskbar_button_of_an_app_that_is_not_running(monkeypatch):
    c = ctx()
    monkeypatch.setattr(show, "taskbar_button", lambda app_id: (object(), 0))
    monkeypatch.setattr(show.uia, "center", lambda e: (650, 1040))
    assert show.open_app(c, "Outlook", "Microsoft.Office.OUTLOOK.EXE.15") is True
    assert c.app.pointer.log == [("press", 650, 1040, "Opening Outlook")]


def test_a_running_app_with_several_windows_is_not_clicked_blind(monkeypatch):
    """A click on its button would only open the list of its windows: point there, then bring the right one up directly."""
    c = ctx()
    monkeypatch.setattr(show, "taskbar_button", lambda app_id: (object(), 3))
    monkeypatch.setattr(show.uia, "center", lambda e: (650, 1040))
    assert show.open_app(c, "Outlook", "x", h=77) is False
    assert c.app.pointer.log == [("glide", 650, 1040, "Opening Outlook"), ("tap",)]


def test_an_app_already_in_front_is_left_alone(monkeypatch):
    monkeypatch.setattr(show, "_in_front", lambda h: True)
    monkeypatch.setattr(show, "taskbar_button", lambda app_id: pytest.fail("not needed"))
    assert show.open_app(ctx(), "Outlook", "x", h=77) is False


def test_switched_off_the_app_is_started_directly(monkeypatch):
    c = ctx(show_work=False)
    started = []
    monkeypatch.setattr(apps.subprocess, "Popen", lambda cmd, **k: started.append(cmd))
    monkeypatch.setattr(apps.uia, "find_window", lambda hint: None)
    monkeypatch.setattr(apps.uia, "wait_for", lambda fn, *a: 5)
    monkeypatch.setattr(apps.uia, "focus_window", lambda h: None)
    monkeypatch.setattr(apps.uia, "windows", lambda: [])
    app = NS(settings=c.app.settings, start_apps=NS(find=lambda n, p=None: [{"Name": "ChatGPT", "AppID": "X!App"}]))
    assert apps.launch(app, "ChatGPT", ctx=c)["status"] == "launched"
    assert started and "shell:AppsFolder" in started[0][1]


def test_switched_on_the_app_is_opened_by_the_mouse_and_not_also_started(monkeypatch):
    c = ctx()
    asked = []
    monkeypatch.setattr(show, "open_app", lambda cx, name, app_id, h=None: asked.append((name, app_id)) or True)
    monkeypatch.setattr(apps.subprocess, "Popen", lambda *a, **k: pytest.fail("clicked already: starting it again would open a second one"))
    monkeypatch.setattr(apps.uia, "find_window", lambda hint: None)
    monkeypatch.setattr(apps.uia, "wait_for", lambda fn, *a: 5)
    monkeypatch.setattr(apps.uia, "focus_window", lambda h: None)
    monkeypatch.setattr(apps.uia, "windows", lambda: [])
    c.app.start_apps = NS(find=lambda n, p=None: [{"Name": "ChatGPT", "AppID": "X!App"}])
    assert apps.launch(c.app, "ChatGPT", ctx=c)["status"] == "launched" and asked == [("ChatGPT", "X!App")]


# ------------------------------------------------------------------ the mouse travels like a hand
def test_the_pointer_takes_longer_for_a_longer_way_but_never_too_long():
    p = Pointer(NS(settings=NS(get=lambda k, d=None: d)), enabled=False)
    p.at = (0, 0)
    near, far = p.travel(100, 0), p.travel(1900, 1000)
    assert 0.25 <= near < far <= 0.7
    assert Pointer(enabled=False).travel(900, 900) == 0.16      # outside a task (no app): as before


def test_the_real_pointer_travels_too_when_nobody_else_holds_the_mouse(monkeypatch):
    import pyautogui

    moves = []
    p = Pointer(NS(settings=NS(get=lambda k, d=None: True)), enabled=False)
    p.you_are_busy = lambda: False
    p.at = (0, 0)
    monkeypatch.setattr(pyautogui, "position", lambda: (0, 0))
    monkeypatch.setattr(pyautogui, "moveTo", lambda x, y, duration=0, tween=None: moves.append((x, y, round(duration, 2))))
    monkeypatch.setattr(pyautogui, "click", lambda *a, **k: moves.append(("click",) + a))
    p.press(900, 600, label="Opening Outlook")
    assert moves[0][:2] == (900, 600) and moves[0][2] >= 0.25 and moves[1][0] == "click"
    moves.clear()
    p.you_are_busy = lambda: True                               # your hand is on the mouse: it stays where you have it
    p.press(900, 600)
    assert not any(m[0] == 900 for m in moves if m[0] != "click")


def test_the_one_mail_the_user_asked_for_is_opened_again_even_when_read_before(monkeypatch):
    """Memory saves the seconds of reading a mail twice; it must not skip showing it when the user said 'open it'."""
    from ramai.tools import outlook_com as oc

    opened = []
    monkeypatch.setattr(oc, "_read_via_window", lambda ol, ns, i, n, view=None: opened.append(i) or
                        {"id": i, "from": "a@b.c", "subject": "s", "body": "text " * 100})
    monkeypatch.setattr(oc, "_mail_seen", {})
    oc._read_window_once(None, None, "m1", 700)
    oc._read_window_once(None, None, "m1", 700)                          # from memory
    oc._read_window_once(None, None, "m1", 700, NS(keep=False))          # shown while reading a batch: from memory too
    assert opened == ["m1"]
    oc._read_window_once(None, None, "m1", 700, NS(keep=True))           # the one mail to show: on the screen again
    assert opened == ["m1", "m1"]
