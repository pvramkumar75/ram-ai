"""The causes of a stuck agent found in the task history: mail batches that timed out, a scheduled job keeping the screen from
the user's own command, and silent waits on the AI service."""
import asyncio
import contextlib
import time

import httpx
import pytest

from ramai import engine, providers, show
from ramai.engine import ToolContext
from ramai.tools import outlook_com as oc
from ramai.tools.base import Args, Tool

from .conftest import wait_for


@pytest.fixture()
def slow_mail(monkeypatch):
    """Outlook in prompt-free mode where each mail takes 30 ms to read."""
    @contextlib.contextmanager
    def com():
        yield type("Ol", (), {"GetNamespace": lambda self, n: None})()

    def read(ol, ns, i, max_chars, view=None):
        time.sleep(0.03)
        if view:
            view.shown += 1
        return {"id": i}

    monkeypatch.setattr(oc, "com", com)
    monkeypatch.setattr(oc, "is_trusted", lambda ol=None: False)
    monkeypatch.setattr(oc, "_read_window_once", read)


def test_a_long_mail_batch_hands_back_what_it_read_instead_of_timing_out(slow_mail):
    ids = [str(n) for n in range(25)]
    got = oc.read_many(ids, budget=0.15)
    assert 2 <= len(got) < 25 and [m["id"] for m in got] == ids[: len(got)]       # in order, so "the rest" is unambiguous


def test_stopping_the_task_stops_the_reading(slow_mail):
    n = {"calls": 0}

    def stop():
        n["calls"] += 1
        return n["calls"] > 3

    assert len(oc.read_many([str(i) for i in range(25)], stop=stop)) == 3


def test_only_the_first_mails_are_shown_one_by_one(slow_mail):
    view = type("V", (), {"shown": 0, "keep": False})()
    assert len(oc.read_many([str(i) for i in range(9)], view=view)) == 9
    assert view.shown == show.FIRST_MAILS


@pytest.mark.asyncio
async def test_your_command_goes_ahead_of_the_scheduled_job(app):
    tool = Tool("ui_click", "x", Args, lambda a, c: None)
    job, mine = ToolContext(app, "s1", "d", schedule={"title": "hourly"}), ToolContext(app, "t1", "d")
    assert await app.executor._screen(job, tool, "ui_click") is None
    waiting = asyncio.create_task(app.executor._screen(mine, tool, "ui_click"))
    await wait_for(lambda: app.orchestrator.user_waiting == 1)
    again = asyncio.create_task(app.executor._screen(job, tool, "ui_click"))   # the job's next step gives way
    assert await asyncio.wait_for(waiting, 2) is None and mine.scratch["screen"]
    await asyncio.sleep(0.05)
    assert not again.done() and job.scratch["lent"]                            # ...and waits for your command to finish
    app.executor.release_screen(mine)
    assert await asyncio.wait_for(again, 2) is None and job.scratch["screen"]
    app.executor.release_screen(job)
    assert app.orchestrator.user_waiting == 0 and not app.orchestrator.screen_lock.locked()


@pytest.mark.asyncio
async def test_two_of_your_own_commands_still_take_turns(app):
    tool = Tool("ui_click", "x", Args, lambda a, c: None)
    one, two = ToolContext(app, "t1", "d"), ToolContext(app, "t2", "d")
    await app.executor._screen(one, tool, "ui_click")
    other = asyncio.create_task(app.executor._screen(two, tool, "ui_click"))
    await wait_for(lambda: app.orchestrator.user_waiting == 1)
    assert await app.executor._screen(one, tool, "ui_click") is None and one.scratch["screen"] and not other.done()
    app.executor.release_screen(one)
    await asyncio.wait_for(other, 2)
    app.executor.release_screen(two)


@pytest.mark.asyncio
async def test_a_slow_ai_service_is_said_not_silent(app, monkeypatch):
    monkeypatch.setattr(engine, "SLOW_NOTE", 0.05)

    async def slow():
        await asyncio.sleep(0.18)
        return {"ok": 1}

    assert await app.orchestrator._patient("t1", ToolContext(app, "t1", "d"), slow()) == {"ok": 1}
    notes = app.db.query("SELECT data FROM audit WHERE task_id='t1' AND event='thought'")
    assert len(notes) >= 2 and "Still waiting for the AI service" in notes[0]["data"]


@pytest.mark.asyncio
async def test_no_answer_twice_ends_the_waiting(monkeypatch):
    async def no_sleep(s):
        return None

    monkeypatch.setattr(providers.asyncio, "sleep", no_sleep)
    calls, notes = [], []

    def never(request):
        calls.append(1)
        raise httpx.ReadTimeout("no answer")

    async with httpx.AsyncClient(transport=httpx.MockTransport(never)) as c:
        with pytest.raises(providers.ProviderError):
            await providers._post_with_retry(c, "https://ai.example/v1/chat/completions", {}, {}, note=notes.append)
    assert len(calls) == 2 and notes


def test_a_text_file_can_be_read_as_a_sheet_and_a_wrong_window_name_lists_the_open_ones(app, docs, monkeypatch):
    from ramai import uia
    from ramai.policy import PolicyError
    from ramai.tools.apps import FocusArgs, t_focus
    from ramai.tools.files import SheetArgs, t_sheet

    ctx = ToolContext(app, "t1", "d")
    (docs / "state.txt").write_text("a\tb\n1\t2\n", encoding="utf-8")
    assert t_sheet(SheetArgs(path=str(docs / "state.txt")), ctx)["rows"] == [["a", "b"], ["1", "2"]]
    monkeypatch.setattr(uia, "find_window", lambda t: None)
    monkeypatch.setattr(uia, "windows", lambda visible_only=True: [(1, "Inbox - Outlook")])
    with pytest.raises(PolicyError, match="Inbox - Outlook"):
        t_focus(FocusArgs(title_contains="Mailbox"), ctx)
