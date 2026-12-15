"""Modify, pause and cancel scheduled tasks - from the Schedules screen and by the agent (which must ask first)."""
import asyncio
import datetime as dt
import json

import pytest

from ramai.engine import NEVER_AUTO
from ramai.scheduler import make_spec

from .conftest import FakeDeepSeek, tool_call, wait_for

HOURLY = {"kind": "hourly", "time": "10:00", "until": "18:00"}


def make(app, title="Rates", ins="Send the rate to me please", spec=HOURLY, allowed=("@me",)):
    return app.scheduler.create(title, ins, dict(spec), list(allowed))


def test_timetables_are_checked():
    assert make_spec({"kind": "hourly", "time": "9:00"}) == {"kind": "hourly", "time": "9:00", "until": "18:00"}
    for bad in ({"kind": "hourly", "time": "18:00", "until": "10:00"}, {"kind": "daily", "time": "25:00"}, {"kind": "weekly"}, {"kind": "once"},
                {"kind": "yearly"}, {"kind": "daily", "time": "soon"}):
        with pytest.raises(ValueError):
            make_spec(bad)
    old = {"kind": "interval", "time": "09:00", "every_minutes": 60, "start": "2026-12-01T09:00:00"}
    assert make_spec({"kind": "interval", "every_minutes": 60}, old)["start"] == old["start"]          # unchanged interval keeps its rhythm
    assert make_spec({"kind": "interval", "every_minutes": 30}, old)["start"] != old["start"]


def test_modify_keeps_the_schedule_and_remembers_what_it_was(app):
    s = make(app)
    r = app.scheduler.update(s["id"], title="Copper rates")
    assert r["id"] == s["id"] and r["title"] == "Copper rates" and r["next_run"] == s["next_run"] and r["allowed"] == ["@me"]
    r = app.scheduler.update(s["id"], spec={"kind": "daily", "time": "23:59"})
    assert r["when"] == "every day at 23:59" and dt.datetime.fromtimestamp(r["next_run"]).strftime("%H:%M") == "23:59"
    assert len(app.scheduler.list()) == 1
    before = json.loads(app.db.query("SELECT data FROM audit WHERE event='schedule_changed' ORDER BY id DESC")[0]["data"])["before"]
    assert before["spec"] == HOURLY and before["instruction"] == "Send the rate to me please"


def test_resuming_a_one_off_in_the_past_says_so(app):
    s = make(app, spec={"kind": "once", "time": "23:59", "date": "2099-01-01"})
    app.db.exec("UPDATE schedules SET spec=?, enabled=0 WHERE id=?", (json.dumps({"kind": "once", "time": "09:00", "date": "2020-01-01"}), s["id"]))
    with pytest.raises(ValueError, match="passed"):
        app.scheduler.set_enabled(s["id"], True)
    assert not app.scheduler.get(s["id"])["enabled"]


async def test_cancel_stops_only_this_schedules_run_and_keeps_the_schedule(app):
    a, b = make(app, "A", "delete the first file please"), make(app, "B", "delete the second file please")
    f = app.settings.get("output_dir")
    for name in ("1.txt", "2.txt"):
        open(f + "/" + name, "w").close()
    app.deepseek = FakeDeepSeek([tool_call("delete_file", {"path": f + "/1.txt"}, "c1"), tool_call("delete_file", {"path": f + "/2.txt"}, "c2")])
    app.loop = asyncio.get_running_loop()
    ta = app.scheduler.run_now(a["id"])
    await wait_for(lambda: len(app.approvals.pending()) == 1)
    tb = app.scheduler.run_now(b["id"])
    await wait_for(lambda: len(app.approvals.pending()) == 2)
    assert app.scheduler.get(a["id"])["running"] and app.scheduler.cancel_run(a["id"]) == 1
    await wait_for(lambda: app.db.one("SELECT state FROM tasks WHERE id=?", (ta,))["state"] == "Cancelled")
    assert tb in app.orchestrator.running and app.scheduler.get(a["id"])["enabled"] and app.scheduler.cancel_run(a["id"]) == 0
    app.orchestrator.emergency_stop()


async def test_the_agent_modifies_only_after_asking_even_when_pre_approved(app):
    s = make(app)
    assert "schedule_update" in NEVER_AUTO
    app.deepseek = FakeDeepSeek([tool_call("schedule_update", {"id": s["id"], "until": "20:00"}), {"role": "assistant", "content": "Changed."}])
    app.loop = asyncio.get_running_loop()
    app.orchestrator.create("run my rates schedule until 8 pm", pre_approve=True)
    ap = await wait_for(lambda: app.approvals.pending())
    assert "CHANGE SCHEDULE: Rates" in ap[0]["summary"] and "to 20:00" in ap[0]["summary"]
    assert app.scheduler.get(s["id"])["spec"]["until"] == "18:00"            # nothing changed yet
    app.approvals.decide(ap[0]["id"], "approve")
    await wait_for(lambda: app.scheduler.get(s["id"])["spec"]["until"] == "20:00")
    assert app.scheduler.get(s["id"])["spec"]["time"] == "10:00"


async def test_the_agent_can_pause_with_approval(app):
    s = make(app)
    app.deepseek = FakeDeepSeek([tool_call("schedule_pause", {"id": s["id"], "paused": True}), {"role": "assistant", "content": "Paused."}])
    app.loop = asyncio.get_running_loop()
    app.orchestrator.create("pause my rates schedule")
    ap = await wait_for(lambda: app.approvals.pending())
    assert "PAUSE SCHEDULE: Rates" in ap[0]["summary"]
    app.approvals.decide(ap[0]["id"], "approve")
    await wait_for(lambda: not app.scheduler.get(s["id"])["enabled"])


def test_screen_endpoints(app):
    from fastapi.testclient import TestClient

    from ramai.server import create_api

    h = {"X-RAM-Token": "T"}
    with TestClient(create_api(app, "T", 8765), base_url="http://127.0.0.1:8765") as c:
        s = c.post("/api/schedules", headers=h, json={"title": "Rates", "instruction": "Send the rate to me please", "kind": "hourly",
                                                      "time": "10:00", "until": "18:00", "allowed": "@me"}).json()
        body = {"title": "Rates v2", "instruction": "Send the new rate to me", "kind": "weekdays", "time": "09:30", "allowed": "@me, a@x.com"}
        r = c.put(f"/api/schedules/{s['id']}", headers=h, json=body)
        assert r.status_code == 200 and r.json()["title"] == "Rates v2" and r.json()["allowed"] == ["@me", "a@x.com"] and "weekday" in r.json()["when"]
        assert c.put(f"/api/schedules/{s['id']}", headers=h, json={**body, "kind": "hourly", "until": "08:00"}).status_code == 400
        assert c.put(f"/api/schedules/{s['id']}", headers=h, json={**body, "instruction": "x"}).status_code == 400
        assert c.put("/api/schedules/nope", headers=h, json=body).status_code == 404
        assert c.post(f"/api/schedules/{s['id']}/cancel", headers=h).json() == {"cancelled": 0}
        assert c.put(f"/api/schedules/{s['id']}", json=body).status_code == 401          # no token, no change


def test_update_never_overwrites_a_development_folder(home, monkeypatch, tmp_path):
    """`ramai update` once replaced unreleased work in a git checkout with the released files."""
    from ramai import cli

    ran = []
    monkeypatch.setattr(cli.subprocess, "call", lambda *a, **k: ran.append(a) or 0)
    monkeypatch.setattr(cli, "_busy", lambda: [])
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    (tmp_path / ".git").mkdir()
    assert cli.cmd_update(None) == 1 and ran == []
    (tmp_path / ".git").rmdir()
    assert cli.cmd_update(None) == 0 and len(ran) == 1              # a normal install still updates
