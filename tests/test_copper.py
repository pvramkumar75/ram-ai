"""The hourly price relay: the search that lost the right chat, the 'received' format, the 10-18 timetable, and no
schedule deleted without asking."""
import asyncio
import datetime as dt
import json

import pytest

from ramai import view
from ramai.engine import NEVER_AUTO
from ramai.ocr import Line
from ramai.policy import PolicyError, Risk
from ramai.scheduler import describe, next_run
from ramai.tools import whatsapp as wa

from .conftest import FakeDeepSeek, tool_call, wait_for


def screen(extra=()):
    raw = [(18, 61, "WhatsApp"), (82, 116, "Chats"), (156, 138, "Q Daily Price Updates"), (222, 132, "All"), (222, 200, "Unread 127"),
           (222, 340, "Favourites"), (296, 115, "Chats"), (352, 204, "Daily Price Updates"), (356, 498, "10:26 am"), (385, 204, "Sam: rates"),
           (457, 116, "Messages"), (513, 122, "Helper"), (518, 518, "Friday"), *extra]
    return [Line(t, x, y, len(t) * 9, 20) for y, x, t in raw]


@pytest.mark.parametrize("preview", ["All set. Every hour from 10 AM to 6 PM I rea...", "Unread messages are waiting", "Favourite supplier list"])
def test_a_message_that_starts_like_a_filter_button_does_not_hide_the_chat(preview):
    rows = wa.Desktop(None).parse_rows(screen([(648, 121, preview), (700, 122, "all")]))
    assert [r["title"] for r in rows] == ["Daily Price Updates"]


def test_clock_and_date():
    assert wa.clock24("6:03 pm") == "18:03" and wa.clock24("12:05 am") == "00:05" and wa.clock24("12:00 PM") == "12:00"
    assert wa.clock24("10:01 a.m.") == "10:01" and wa.clock24("10:01") is None and wa.clock24("31:00 pm") is None
    assert wa.day_month("30-11-26 PM") == "30 Nov" and wa.day_month("1/2/2027") == "1 Feb" and wa.day_month("no date") is None


def L(*rows):
    return [Line(t, 1330 if t.endswith("m") and ":" in t and len(t) < 10 else 695, y, 200, 20) for y, t in rows]


def test_received_format_and_refusal_without_a_time():
    got = {"line": "Copper 12340 (-5)", "received": "10:01", "day": "30 Nov", "stamp": "30-11-26 9:59:50 AM"}
    assert wa.compose_relay(got, True, "received") == "Copper 12340 (-5)\nReceived 10:01, 30 Nov"
    assert wa.compose_relay(got, True, "list_stamp") == "Copper 12340 (-5)\n30-11-26 9:59:50 AM"
    with pytest.raises(PolicyError, match="received time"):                                       # never guessed
        wa.compose_relay({**got, "received": None}, True, "received")


def test_arrival_time_is_the_bottom_of_the_same_bubble_only():
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (1500, 900), (239, 234, 226))                  # wallpaper
    d = ImageDraw.Draw(img)
    d.rectangle((680, 100, 1400, 400), fill=(255, 255, 255))             # the list's bubble
    d.rectangle((680, 410, 1400, 600), fill=(255, 255, 255))             # the next message
    shot = (img, (0, 0, 1500, 900))
    lines = L((130, "LME (Rates In $/MT)"), (160, "Copper 12340 (-5)"), (370, "10:01 am"), (440, "MCX"), (570, "10:07 am"))
    assert wa.arrival_time(lines, shot, "Copper 12340 (-5)", None, 800)[:2] == ("found", "10:01")
    unreadable = L((160, "Copper 12340 (-5)"), (440, "MCX"), (570, "10:07 am"))
    assert wa.arrival_time(unreadable, shot, "Copper 12340 (-5)", None, 800)[:2] == ("lost", None)   # not the next one's time
    d.rectangle((680, 400, 1400, 900), fill=(255, 255, 255))             # a long bubble running past the screen
    assert wa.arrival_time(L((160, "Copper 12340 (-5)"), (440, "Zinc")), shot, "Copper 12340 (-5)", None, 800)[0] == "open"
    later = L((150, "Tin 38295"), (500, "6:03 pm"))                      # scrolled on: the line has left the screen
    assert wa.arrival_time(later, shot, "Copper 12340 (-5)", 688, 800)[:2] == ("found", "18:03")


def test_the_routine_follows_the_bubble_down_to_its_time(app):
    from ramai.engine import ToolContext

    d = wa.Desktop(None)
    top = L((130, "30-11-26 9:59:50 AM"), (160, "LME (Rates In $/MT)"), (190, "Copper 12340 (-5)"), (700, "Zinc"))
    end = L((150, "Tin"), (400, "10:01 am"))
    looks = iter([top, top, top])
    moves = []
    d.open_chat = lambda *a, **k: "Daily"
    d.scroll_to_newest = lambda ctx: None
    d.bubble_bottom = lambda: 800
    d.wheel = moves.append
    d.conversation_shot = lambda scale=1.5: (next(looks, end), None)
    got = d.extract("Daily", "LME (Rates In $/MT)", "Copper", ToolContext(app, "t", "d"), need="received")
    assert got["found"] and got["received"] == "10:01" and got["day"] == "30 Nov" and moves == [-1]


def test_hourly_runs_on_the_hour_inside_the_window_only():
    spec = {"kind": "hourly", "time": "10:00", "until": "18:00"}
    at = lambda *a: next_run(spec, dt.datetime(*a))
    assert at(2026, 11, 30, 9, 15) == dt.datetime(2026, 11, 30, 10, 0)
    assert at(2026, 11, 30, 10, 0) == dt.datetime(2026, 11, 30, 11, 0)
    assert at(2026, 11, 30, 17, 30) == dt.datetime(2026, 11, 30, 18, 0)
    assert at(2026, 11, 30, 18, 0) == dt.datetime(2026, 12, 1, 10, 0)             # nothing at night
    assert at(2026, 11, 30, 23, 50) == dt.datetime(2026, 12, 1, 10, 0)
    assert describe(spec) == "every hour from 10:00 to 18:00, every day"


async def test_the_agent_cannot_delete_a_schedule_without_asking(app):
    assert app.registry.get("schedule_delete").risk == Risk.HIGH and "schedule_delete" in NEVER_AUTO
    s = app.scheduler.create("Rates", "RUN TOOL calculate {}", {"kind": "hourly", "time": "10:00", "until": "18:00"}, [])
    app.deepseek = FakeDeepSeek([tool_call("schedule_delete", {"id": s["id"]}), {"role": "assistant", "content": "Not deleted."}])
    app.loop = asyncio.get_running_loop()
    app.orchestrator.create("tidy my schedules", pre_approve=True)               # even a pre-approved task must ask
    ap = await wait_for(lambda: app.approvals.pending())
    assert "DELETE SCHEDULE: Rates" in ap[0]["summary"] and app.scheduler.get(s["id"])
    app.approvals.decide(ap[0]["id"], "approve")
    await wait_for(lambda: app.scheduler.get(s["id"]) is None)
    row = await wait_for(lambda: app.db.one("SELECT data FROM audit WHERE event='schedule_deleted'"))     # written just after the delete
    kept = json.loads(row["data"])
    assert kept["title"] == "Rates" and kept["spec"]["kind"] == "hourly"          # enough to put it back


def test_corner_mouse_is_only_moved_when_nobody_is_using_it(monkeypatch):
    moved = []

    class U:
        def GetCursorPos(self, p):
            p._obj.x, p._obj.y = 0, 0
            return 1

        def GetSystemMetrics(self, i):
            return (1920, 1080)[i]

        def SetCursorPos(self, x, y):
            moved.append((x, y))

    monkeypatch.setattr(view, "u32", U())
    monkeypatch.setattr(view, "idle_seconds", lambda: 0.2)           # the user's hand is on it: their emergency stop stays
    assert view.unpark_mouse() is False and moved == []
    monkeypatch.setattr(view, "idle_seconds", lambda: 30)
    assert view.unpark_mouse() is True and moved == [(960, 540)]
