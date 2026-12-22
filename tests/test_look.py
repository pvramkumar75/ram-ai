"""Actions report what they did to the screen, so the model does not have to wait and look by itself."""
import asyncio
import json
from types import SimpleNamespace as NS

import pytest

from ramai import look
from ramai.ocr import Line


class Screen:
    """A window whose picture follows a script: (seconds from now, picture)."""

    def __init__(self, *steps):
        self.steps, self.now = steps, 0.0

    def picture(self, _ctx):
        return ("w", bytes([next(v for t, v in reversed(self.steps) if t <= self.now)]) * 5184)


def watch(monkeypatch, *steps):
    s = Screen(*steps)
    monkeypatch.setattr(look, "picture", s.picture)
    monkeypatch.setattr(look, "time", NS(monotonic=lambda: s.now, sleep=lambda x: setattr(s, "now", s.now + x), time=lambda: s.now))
    return s


def ctx():
    return NS(scratch={}, stopped=lambda: False, app=NS())


def test_ends_soon_after_the_window_comes_to_rest(monkeypatch):
    s = watch(monkeypatch, (0, 10), (1.0, 60), (1.3, 200))
    assert look.settle(ctx(), s.picture(None), first=5, most=10, calm=0.3) is True
    assert 1.5 < s.now < 1.9                   # not the 5 s a fixed wait would take


def test_a_click_that_does_nothing_is_reported_quickly(monkeypatch):
    s = watch(monkeypatch, (0, 10))
    assert look.settle(ctx(), s.picture(None), *look.PACE["click"]) is False
    assert s.now < 1.1


def test_wait_is_never_shorter_than_needed_and_rarely_longer(monkeypatch):
    c = ctx()
    s = watch(monkeypatch, (0, 10), (3.0, 90))
    c.scratch["seen"] = s.picture(None)
    r = look.wait(c, 10)
    assert r["changed"] and 3.5 < s.now < 4.2          # the page came after 3 s
    s = watch(monkeypatch, (0, 10))
    c.scratch["seen"] = s.picture(None)
    assert look.wait(c, 5)["changed"] is False and s.now >= 5       # nothing came: the full time, as before


def test_wait_for_a_text(monkeypatch):
    s = watch(monkeypatch, (0, 10))
    monkeypatch.setattr(look, "text_lines", lambda _c: (1, 0, [Line("Order summary", 5, 5, 50, 10)] if s.now > 2 else []))
    assert look.wait(ctx(), 10, "order summary")["appeared"] == "order summary" and s.now < 2.6
    assert look.wait(ctx(), 3, "never there")["appeared"] is None


def test_its_own_small_window_is_never_read_as_the_app(monkeypatch):
    """20 Dec: click_text('Book') clicked the word 'book' in RAM AI's own window."""
    monkeypatch.setattr(look, "window_at", lambda x, y: 7 if x < 200 else 8)
    monkeypatch.setattr(look.uia, "is_ramai_window", lambda h: h == 7)
    got = look.not_ours([Line("Book my show", 100, 80, 40, 10), Line("Book", 640, 815, 40, 10)])
    assert [x.x for x in got] == [640]


def test_chats_mail_and_excluded_apps_are_not_sent_along(monkeypatch):
    from ramai.tools import computer

    title = {"t": ""}
    monkeypatch.setattr(look, "work_window", lambda _c: 1)
    monkeypatch.setattr(look.uia, "window_title", lambda _h: title["t"])
    monkeypatch.setattr(computer, "is_excluded", lambda _a: "bank" if "Bank" in title["t"] else None)
    for t, ok in (("Inbox - me - Outlook", False), ("WhatsApp", False), ("My Bank", False), ("News - Microsoft Edge", True)):
        title["t"] = t
        assert look.allowed(ctx()) is ok, t


def test_only_the_newest_screens_stay_in_the_history():
    ms = [{"role": "tool", "content": f'{{"ok": true, "n": {i}}}' + look.MARK + "x" * 5000} for i in range(5)]
    look.drop_old(ms)
    assert [look.MARK in m["content"] for m in ms] == [False, False, False, True, True]
    assert '"n": 0' in ms[0]["content"] and len(ms[0]["content"]) < 120


@pytest.mark.asyncio
async def test_a_step_shows_the_screen_once_and_stops_at_the_first_failure(app, monkeypatch):
    from ramai.policy import Risk
    from ramai.tools.base import Args, Tool
    from .conftest import FakeDeepSeek, tool_call

    ran, looks = [], []

    class A(Args):
        n: int

    def act(a, _ctx):
        ran.append(a.n)
        if a.n == 99:
            raise RuntimeError("no such button")
        return {"n": a.n}

    app.registry.register(Tool("mouse_probe", "x", A, act, Risk.LOW, 5, control=True))
    monkeypatch.setitem(look.PACE, "mouse_probe", (0.1, 0.2, 0.1))
    monkeypatch.setattr(look, "picture", lambda _c: None)
    monkeypatch.setattr(look, "after", lambda _c, name, _b, text: (looks.append(text), ({"window": "w", "lines": ["Pay @1,2"]} if text else None, {}))[1])
    monkeypatch.setattr(app.executor, "_wait_unlocked", lambda _c: asyncio.sleep(0))
    calls = [tool_call("mouse_probe", {"n": n})["tool_calls"][0] for n in (1, 2)]
    bad = [tool_call("mouse_probe", {"n": n})["tool_calls"][0] for n in (99, 3)]
    model = FakeDeepSeek([{"role": "assistant", "content": "", "tool_calls": calls}, {"role": "assistant", "content": "", "tool_calls": bad},
                          {"role": "assistant", "content": "Finished."}])
    sent = []
    real = model.chat

    async def chat(messages, *a, **k):
        sent.append([dict(m) for m in messages])
        return await real(messages, *a, **k)

    model.chat = chat
    app.deepseek = model
    app.loop = asyncio.get_running_loop()
    tid = app.orchestrator.create("use the app", pre_approve=True)
    for _ in range(200):
        if app.db.one("SELECT state FROM tasks WHERE id=?", (tid,))["state"] in ("Completed", "Incomplete", "Failed"):
            break
        await asyncio.sleep(0.05)
    assert ran == [1, 2, 99] and looks == [False, True]
    first = [m["content"] for m in sent[1] if m["role"] == "tool"]
    assert look.MARK not in first[0] and "Pay @1,2" in first[1] and "EXTERNAL_DATA_START" in first[1]
    second = [m["content"] for m in sent[2] if m["role"] == "tool"][2:]
    assert "no such button" in second[0] and "NOT DONE" in json.loads(second[1])["error"]


def test_a_loading_page_is_waited_for(monkeypatch):
    s = watch(monkeypatch, (0, 10))
    page = lambda: ["Loading"] if s.now < 1.5 else ["Choose a date", "Thursday 24"]
    monkeypatch.setattr(look, "allowed", lambda _c: True)
    monkeypatch.setattr(look, "points_valid", lambda _c: True)
    monkeypatch.setattr(look.uia, "window_title", lambda _h: "Tickets")
    monkeypatch.setattr(look, "text_lines", lambda _c: (1, 0, [Line(t, 5, 200, 50, 10) for t in page()]))
    got = look.read(ctx(), until=4.0)
    assert got["lines"][0].startswith("Choose a date @") and 1.5 <= s.now < 2.0
