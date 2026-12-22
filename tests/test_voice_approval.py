"""Approving by voice: RAM AI reads the action out and asks for "confirm"; a plain yes, an unasked answer, or a button-only kind never approves."""
import asyncio

import pytest

from .conftest import wait_for
from ramai.engine import ToolContext

pytestmark = pytest.mark.asyncio

SEND = "SEND EMAIL from Outlook\nTo: ravi@example.com\nSubject: Quote\n--- message ---\nHello\nReversible: NO"


async def ask(app, tool="send_email", summary=SEND):
    app.loop = asyncio.get_running_loop()
    ctx = ToolContext(app, "t1", "d")
    task = asyncio.create_task(app.approvals.request(ctx, "approval", tool, "h-" + tool, summary, "high"))
    ap = await wait_for(lambda: app.approvals.pending())
    return task, ap[0]


def asked_long_ago(app, aid):
    app.approvals._voice_asked[aid] -= 5          # the confirm comes a few seconds after it was read out


async def test_a_spoken_confirm_approves_only_after_the_action_was_read_out(app):
    task, ap = await ask(app)
    with pytest.raises(ValueError, match="read this action out"):
        app.approvals.decide_by_voice(ap["id"], "approve")                      # nothing was asked yet
    assert app.approvals.pending()
    assert app.approvals.voice_ask(ap["id"]) is True
    with pytest.raises(ValueError, match="read this action out"):
        app.approvals.decide_by_voice(ap["id"], "approve")                      # too soon: this is the voice reading it out
    asked_long_ago(app, ap["id"])
    assert app.approvals.decide_by_voice(ap["id"], "approve")["status"] == "approved"
    assert (await task)["status"] == "approved"
    row = app.db.one("SELECT data FROM audit WHERE event='approval_approved'")
    assert '"via": "voice"' in row["data"]


async def test_saying_no_is_always_accepted(app):
    task, ap = await ask(app)
    assert app.approvals.decide_by_voice(ap["id"], "reject")["status"] == "rejected"
    assert (await task)["status"] == "rejected"


@pytest.mark.parametrize("tool", ["control_session", "pair_device", "remember", "install_package", "run_command", "run_python"])
async def test_button_only_kinds_never_take_a_spoken_yes(app, tool):
    task, ap = await ask(app, tool, "Do it\nReversible: NO")
    assert app.approvals.voice_ask(ap["id"]) is False
    app.approvals._voice_asked[ap["id"]] = 1.0                                  # even if something marked it as asked
    with pytest.raises(ValueError, match="press the button"):
        app.approvals.decide_by_voice(ap["id"], "approve")
    assert app.approvals.pending()
    app.approvals.decide(ap["id"], "reject")


async def test_it_can_be_switched_off_in_settings(app):
    app.settings.set("voice_approvals", False)
    task, ap = await ask(app)
    assert app.approvals.voice_ask(ap["id"]) is False
    with pytest.raises(ValueError, match="press the button"):
        app.approvals.decide_by_voice(ap["id"], "approve")
    app.approvals.decide(ap["id"], "reject")


async def test_one_confirm_covers_one_action_only(app):
    task, ap = await ask(app)
    app.approvals.voice_ask(ap["id"])
    asked_long_ago(app, ap["id"])
    app.approvals.decide_by_voice(ap["id"], "approve")
    await task
    task2, ap2 = await ask(app, summary=SEND.replace("Quote", "Other"))
    assert ap2["id"] != ap["id"]
    with pytest.raises(ValueError, match="read this action out"):
        app.approvals.decide_by_voice(ap2["id"], "approve")                     # the earlier confirm does not carry over
    app.approvals.decide(ap2["id"], "reject")


async def test_questions_are_not_approvals(app):
    app.loop = asyncio.get_running_loop()
    ctx = ToolContext(app, "t1", "d")
    task = asyncio.create_task(app.approvals.request(ctx, "question", "ask_user", "h", "Which Ravi?", "low"))
    ap = (await wait_for(lambda: app.approvals.pending()))[0]
    assert app.approvals.voice_ask(ap["id"]) is False
    app.approvals.decide(ap["id"], "reject")


async def test_the_window_is_told_which_approvals_may_be_confirmed_by_voice(app):
    from fastapi.testclient import TestClient

    from ramai.server import create_api

    h = {"X-RAM-Token": "T"}
    with TestClient(create_api(app, "T", 8765), base_url="http://127.0.0.1:8765") as c:
        task, ap = await ask(app)                          # after start-up, which clears approvals left over from an earlier run
        assert c.get("/api/approvals", headers=h).json()[0]["voice"] is True
        assert c.post(f"/api/approvals/{ap['id']}", headers=h, json={"decision": "approve", "via": "voice"}).status_code == 409   # not asked
        assert c.post(f"/api/approvals/{ap['id']}/voice_ask", headers=h).json() == {"asked": True}
        app.approvals._voice_asked[ap["id"]] -= 5
        assert c.post(f"/api/approvals/{ap['id']}", headers=h, json={"decision": "approve", "via": "voice"}).json() == {"status": "approved"}
    assert (await task)["status"] == "approved"
