"""Only the tools a task needs are sent to the model (lighter, faster requests); the model can add more at any time."""
import asyncio
import json

import pytest

from ramai import routing

from .conftest import FakeDeepSeek, tool_call, wait_for


def names(app, groups):
    return {s["function"]["name"] for s in app.registry.specs(app, routing.include(groups))}


def test_every_tool_is_placed_on_purpose(app):
    """A new tool must be added to a group (or the core) in routing.py, otherwise it is sent on every task."""
    assert routing.unassigned(app.registry) == []


@pytest.mark.parametrize("text,expect", [
    ("summarise today's mail", {"mail"}),
    ("send a WhatsApp message to Ravi: running late", {"whatsapp"}),
    ("what is the copper price today", {"web"}),
    ("list the files on my Desktop", {"files"}),
    ("save the mail attachments to my Documents folder", {"mail", "files"}),
    ("analyse sales.xlsx and make a chart", {"code", "files"}),
    ("every weekday at 9 send me the LME rate", {"schedule", "web"}),
    ("log in to SAP and download the stock report", {"screen", "files"}),
])
def test_the_request_picks_its_groups(text, expect):
    assert routing.select(text) >= expect


def test_vague_requests_get_every_tool():
    assert routing.select("do the usual thing") is None
    assert routing.include(None) is None


def test_a_mail_task_does_not_carry_the_other_tools(app):
    got = names(app, routing.select("summarise today's mail"))
    assert "outlook_list_messages" in got and "ask_user" in got and "screenshot" in got      # mail + core
    assert not any(n.startswith("whatsapp_") for n in got) and not {"run_python", "schedule_create", "click"} & got
    full = len(json.dumps(app.registry.specs(app)))
    part = len(json.dumps(app.registry.specs(app, routing.include(routing.select("summarise today's mail")))))
    assert part < full * 0.5


def test_limits_are_not_part_of_routing(app):
    """Hiding a tool never grants anything: sending still needs approval, whatever the tool list looks like."""
    from ramai.policy import Risk
    assert app.registry.get("send_email").risk != Risk.READ and app.registry.get("delete_file").risk != Risk.READ


async def test_the_model_can_ask_for_more_tools_and_gets_them_next_step(app):
    ds = FakeDeepSeek([tool_call("need_tools", {"groups": ["whatsapp"]}), {"role": "assistant", "content": "Done."}])
    app.deepseek, app.loop = ds, asyncio.get_running_loop()
    tid = app.orchestrator.create("summarise today's mail")
    await wait_for(lambda: app.db.one("SELECT state FROM tasks WHERE id=?", (tid,))["state"] in ("Completed", "Incomplete", "Failed"))
    first, second = set(ds.tools_seen[0]), set(ds.tools_seen[1])
    assert "outlook_list_messages" in first and "whatsapp_open" not in first and "need_tools" in first
    assert "whatsapp_open" in second and "outlook_list_messages" in second
    ev = app.db.query("SELECT data FROM audit WHERE task_id=? AND event='tools_selected'", (tid,))
    assert json.loads(ev[0]["data"])["groups"] == ["mail"]


async def test_switching_it_off_sends_everything(app):
    app.settings.set("tool_routing", False)
    ds = FakeDeepSeek([{"role": "assistant", "content": "Done."}])
    app.deepseek, app.loop = ds, asyncio.get_running_loop()
    app.orchestrator.create("summarise today's mail")
    await wait_for(lambda: ds.tools_seen)
    assert len(ds.tools_seen[0]) == len(app.registry.specs(app))
