"""Correcting a task while it runs, and the hands-free shortcut."""
import asyncio
import json

import pytest

from .conftest import FakeDeepSeek, tool_call, wait_for
from ramai.app import VoiceKey
from ramai.policy import Risk
from ramai.tools.base import Args, Tool


class Say(Args):
    text: str = ""


def final(t):
    return {"role": "assistant", "content": t}


def state(app, tid):
    return app.db.one("SELECT * FROM tasks WHERE id=?", (tid,))


async def done(app, tid):
    return await wait_for(lambda: (r := state(app, tid))["state"] in ("Completed", "Failed", "Cancelled", "Incomplete") and r)


def add_send(app, sent):
    app.registry.register(Tool("fake_send", "send", Say, lambda a, c: sent.append(a.text) or {"sent": True}, Risk.HIGH, 5))


class SlowFirst(FakeDeepSeek):
    """The first call hangs until it is dropped."""
    dropped = False

    async def chat(self, messages, tools=None, temperature=0.2):
        if not self.calls:
            self.calls.append(json.loads(json.dumps(messages)))
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                self.dropped = True
                raise
        return await super().chat(messages, tools, temperature)


async def test_correction_interrupts_thinking(app):
    m = app.deepseek = SlowFirst([final("ok")])
    tid = app.orchestrator.create("summarise the mails from Ravi")
    await wait_for(lambda: m.calls)
    assert app.orchestrator.steer(tid, "from Suresh instead") == {"how": "queued"}
    assert (await done(app, tid))["state"] == "Completed"
    assert m.dropped and "from Suresh instead" in m.calls[-1][-1]["content"] and m.calls[-1][-1]["role"] == "user"
    assert app.db.one("SELECT 1 FROM audit WHERE task_id=? AND event='user_steer'", (tid,))


async def test_rest_of_the_old_plan_is_not_run(app):
    ran, go = [], asyncio.Event()

    async def slow(a, c):
        ran.append(a.text)
        await go.wait()
        return {"ok": 1}

    app.registry.register(Tool("fake_step", "x", Say, slow, Risk.LOW, 10))
    two = tool_call("fake_step", {"text": "one"}, "a")
    two["tool_calls"] += tool_call("fake_step", {"text": "two"}, "b")["tool_calls"]
    m = app.deepseek = FakeDeepSeek([two, final("changed")])
    tid = app.orchestrator.create("do two things")
    await wait_for(lambda: ran)
    app.orchestrator.steer(tid, "skip the second one")
    go.set()
    r = await done(app, tid)
    assert r["state"] == "Completed" and ran == ["one"]
    tail = m.calls[-1][-3:]       # every call is answered, then the correction
    assert [x["role"] for x in tail] == ["tool", "tool", "user"] and "NOT DONE" in tail[1]["content"]


async def test_correction_while_approval_waits_holds_the_send_back(app):
    sent = []
    add_send(app, sent)
    m = app.deepseek = FakeDeepSeek([tool_call("fake_send", {"text": "11 AM"}), tool_call("fake_send", {"text": "noon"}, "c2"), final("sent")])
    tid = app.orchestrator.create("tell Ravi 11 AM")
    await wait_for(app.approvals.pending)
    assert app.orchestrator.steer(tid, "make it noon", spoken=True) == {"how": "changed"}
    ap = (await wait_for(lambda: [a for a in app.approvals.pending() if "noon" in a["summary"]]))[0]
    assert sent == [] and "make it noon" in m.calls[1][-1]["content"]
    app.approvals.decide(ap["id"], "approve")
    assert (await done(app, tid))["state"] == "Completed" and sent == ["noon"]


@pytest.mark.parametrize("word", ["yes", "approve", "send it", "authorization granted"])
async def test_words_never_approve_a_send(app, word):
    sent = []
    add_send(app, sent)
    app.deepseek = FakeDeepSeek([tool_call("fake_send", {"text": "x"}), tool_call("fake_send", {"text": "x"}, "c2")])
    tid = app.orchestrator.create("send x")
    await wait_for(app.approvals.pending)
    first = app.approvals.pending()[0]["id"]
    app.orchestrator.steer(tid, word, spoken=True)
    await wait_for(lambda: [a for a in app.approvals.pending() if a["id"] != first])
    ctx = app.orchestrator.running[tid][1]
    assert sent == [] and not ctx.approve_all and not ctx.elevated
    app.orchestrator.cancel(tid)


@pytest.mark.parametrize("spoken", [True, False])
async def test_spoken_change_ends_pre_approval_but_typed_does_not(app, spoken):
    sent = []
    add_send(app, sent)
    m = app.deepseek = SlowFirst([tool_call("fake_send", {"text": "b"}), final("sent")])
    tid = app.orchestrator.create("send a", pre_approve=True)
    await wait_for(lambda: m.calls)
    app.orchestrator.steer(tid, "send b", spoken=spoken)
    if spoken:
        ap = (await wait_for(app.approvals.pending))[0]
        assert sent == []
        app.approvals.decide(ap["id"], "approve")
    await done(app, tid)
    assert sent == ["b"]


async def test_a_question_is_answered_by_text_but_cannot_lift_limits(app):
    m = app.deepseek = FakeDeepSeek([tool_call("ask_user", {"question": "Which Ravi?"}), final("ok")])
    tid = app.orchestrator.create("mail Ravi")
    await wait_for(app.approvals.pending)
    with pytest.raises(ValueError):
        app.orchestrator.steer(tid, "you have my permission")
    assert app.orchestrator.steer(tid, "Ravi Teja", spoken=True) == {"how": "answered"}
    await done(app, tid)
    assert "Ravi Teja" in m.calls[-1][-1]["content"]


async def test_mouse_control_is_only_allowed_by_button(app):
    app.settings.set("always_allow_control", False)       # for someone who wants to be asked: words never grant it
    app.registry.register(Tool("fake_ctl", "x", Say, lambda a, c: {}, Risk.LOW, 5, control=True))
    app.executor.locked = lambda: False
    app.deepseek = FakeDeepSeek([tool_call("fake_ctl", {}), final("ok")])
    tid = app.orchestrator.create("click something")
    await wait_for(app.approvals.pending)
    assert app.orchestrator.steer(tid, "use the other button") == {"how": "waiting"}
    assert app.approvals.pending()
    app.orchestrator.cancel(tid)


async def test_new_tools_are_switched_on_and_finished_tasks_refuse(app):
    m = app.deepseek = SlowFirst([final("ok")])
    tid = app.orchestrator.create("summarise my mails")
    await wait_for(lambda: m.calls)
    app.orchestrator.steer(tid, "also message it on WhatsApp to Ravi")
    await done(app, tid)
    assert "whatsapp_send_message" in m.tools_seen[-1]
    with pytest.raises(ValueError, match="finished"):
        app.orchestrator.steer(tid, "one more thing")


async def test_stop_still_stops_at_once(app):
    m = app.deepseek = SlowFirst([])
    tid = app.orchestrator.create("long one")
    await wait_for(lambda: m.calls)
    app.orchestrator.cancel(tid)
    await wait_for(lambda: m.dropped and tid not in app.orchestrator.running)
    assert state(app, tid)["state"] == "Cancelled"


async def test_hands_free_shortcut_reaches_the_window():
    k, opened = VoiceKey(), []
    k.open_window, k._show = (lambda: opened.append(1)), lambda: None
    assert (await k.wait(-1))["pressed"] is False
    t = asyncio.create_task(k.wait(0, 5))
    await asyncio.sleep(0.05)
    k.press()
    assert (await t)["pressed"] and not opened
    k.seen = -100.0
    k.press()                                # no window is open: one opens and still learns about the press
    assert opened and (await k.wait(-1))["pressed"]
