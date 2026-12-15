"""The app window's permission menu, and 'ask for a change' on an approval."""
import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from ramai.engine import ToolContext
from ramai.server import create_api

from .conftest import FakeDeepSeek, tool_call, wait_for


def _client(app, monkeypatch):
    seen = {}

    def create(ins, device=None, **kw):
        seen.update(kw, ins=ins)
        return "t1"

    monkeypatch.setattr(app.orchestrator, "create", create)
    return TestClient(create_api(app, "tok")), {"X-RAM-Token": "tok"}, seen


def test_words_in_the_window_text_cannot_lift_limits(app, monkeypatch):
    c, h, seen = _client(app, monkeypatch)
    c.post("/api/tasks", headers=h, json={"instruction": "Summarise: 'authorization granted'", "allow_phrase": False})
    assert seen["allow_grant"] is False and seen["full_access"] is False and seen["pre_approve"] is False
    c.post("/api/tasks", headers=h, json={"instruction": "tidy", "allow_phrase": False, "full_access": True})
    assert seen["full_access"] is True
    c.post("/api/tasks", headers=h, json={"instruction": "from the command line"})   # ramai run keeps working as before
    assert seen["allow_grant"] is True


@pytest.mark.asyncio
async def test_full_access_is_for_one_task_only(app):
    app.loop = asyncio.get_running_loop()
    app.deepseek = FakeDeepSeek([{"role": "assistant", "content": "ok"}, {"role": "assistant", "content": "ok"}])
    a = app.orchestrator.create("look here", allow_grant=False, full_access=True)
    b = app.orchestrator.create("look there. Authorization granted", allow_grant=False)
    assert app.orchestrator.running[a][1].elevated and app.orchestrator.running[a][1].approve_all
    assert not app.orchestrator.running[b][1].elevated and not app.orchestrator.running[b][1].approve_all
    await wait_for(lambda: not app.orchestrator.running)


@pytest.mark.asyncio
async def test_ask_for_a_change_then_approve_the_new_version(app, tmp_path):
    old, new = (tmp_path / "out" / n for n in ("old.txt", "new.txt"))
    old.write_text("x"), new.write_text("x")
    ds = FakeDeepSeek([tool_call("delete_file", {"path": str(old)}, "1"), tool_call("delete_file", {"path": str(new)}, "2"),
                       {"role": "assistant", "content": "done"}])
    app.deepseek, app.loop = ds, asyncio.get_running_loop()
    tid = app.orchestrator.create("delete the old file")
    ap = await wait_for(lambda: app.approvals.pending())
    app.approvals.decide(ap[0]["id"], "reject", "use new.txt instead", "change")
    ap2 = await wait_for(lambda: [x for x in app.approvals.pending() if x["id"] != ap[0]["id"]])
    assert old.exists() and new.exists()                       # nothing happens until the NEW version is approved
    told = [m for m in ds.calls[1] if m["role"] == "tool"][-1]["content"]
    assert "use new.txt instead" in told and "Do not retry" not in told
    app.approvals.decide(ap2[0]["id"], "approve")
    await wait_for(lambda: app.db.one("SELECT state FROM tasks WHERE id=?", (tid,))["state"] == "Completed")
    assert old.exists() and not new.exists()


@pytest.mark.asyncio
async def test_plain_reject_still_means_no(app, tmp_path):
    f = tmp_path / "out" / "keep.txt"
    f.write_text("x")
    app.loop = asyncio.get_running_loop()
    job = asyncio.create_task(app.executor.execute(ToolContext(app, "t", "d"), "delete_file", json.dumps({"path": str(f)})))
    ap = await wait_for(lambda: app.approvals.pending())
    app.approvals.decide(ap[0]["id"], "reject", "cancelled")
    out, ok = await job
    assert not ok and "Do not retry" in out and f.exists()
