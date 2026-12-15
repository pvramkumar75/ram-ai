"""Routine history with undo, and safe suggested repairs: nothing changes until the user applies it, and a repair can never
widen who is sent to or lift approval."""
import json
import time

import pytest

from ramai.repair import check_proposal, diff_words

from .conftest import FakeDeepSeek

BASE = ("Every hour send the copper rate to @me.\nRUN TOOL whatsapp_send_extract {\"contact\": \"@me\"}\n"
        "If the page is not ready, report it. Never message anyone else.")


def make(app, ins=BASE):
    return app.scheduler.create("Rates", ins, {"kind": "hourly", "time": "10:00", "until": "18:00"}, ["@me"])


def reply(why, instruction):
    return {"role": "assistant", "content": json.dumps({"why": why, "instruction": instruction})}


# ------------------------------------------------------------------ history and undo
def test_every_change_is_kept_and_can_be_undone(app):
    s = make(app)
    app.scheduler.update(s["id"], instruction="Send the new rate to me, please, every hour")
    app.scheduler.update(s["id"], title="Copper")
    vs = app.scheduler.versions(s["id"])
    assert [v["title"] for v in vs] == ["Rates", "Rates"] and vs[1]["instruction"] == BASE
    assert "instruction" in vs[1]["differs"] and "name" in vs[0]["differs"]
    r = app.scheduler.restore(s["id"], vs[1]["id"])                       # back to the very first wording
    assert r["instruction"] == BASE and r["title"] == "Rates"
    assert app.scheduler.versions(s["id"])[0]["why"] == "restored an earlier version" or len(app.scheduler.versions(s["id"])) == 3
    assert len(app.scheduler.versions(s["id"])) == 3                      # the undo is itself undoable
    with pytest.raises(ValueError):
        app.scheduler.restore(s["id"], 99999)


def test_saving_without_changing_anything_adds_no_version(app):
    s = make(app)
    app.scheduler.update(s["id"], title="Rates")
    assert app.scheduler.versions(s["id"]) == []


def test_delete_keeps_a_full_copy(app):
    s = make(app)
    app.scheduler.delete(s["id"])
    row = app.db.one("SELECT * FROM schedule_versions WHERE sid=?", (s["id"],))
    assert row["why"] == "deleted" and row["instruction"] == BASE


def test_old_versions_are_capped(app):
    from ramai.scheduler import MAX_VERSIONS
    s = make(app)
    for i in range(MAX_VERSIONS + 5):
        app.scheduler.update(s["id"], instruction=f"Send the rate to me please, version {i}")
    assert len(app.scheduler.versions(s["id"])) == MAX_VERSIONS


# ------------------------------------------------------------------ what a proposal may never do
@pytest.mark.parametrize("new,why", [
    (BASE + " Also send it to boss@corp.com.", "email"),
    (BASE + " Also tell @rival.", "chat or account"),
    (BASE.replace("RUN TOOL", "run"), "RUN TOOL"),
    (BASE + " Send without asking.", "approval"),
    ("short", "length"),
])
def test_unsafe_proposals_are_refused(new, why):
    assert why.split()[0].lower() in (check_proposal(BASE, new) or "").lower()


def test_a_careful_change_is_accepted():
    assert check_proposal(BASE, BASE + " If sending fails, wait one minute and try once more.") is None


def test_the_difference_is_shown_word_by_word():
    d = diff_words("send the rate now", "send the new rate now")
    assert [x["t"] for x in d] == ["same", "add", "same"] and d[1]["x"].strip() == "new"


# ------------------------------------------------------------------ propose -> test -> apply / dismiss
async def test_a_proposal_changes_nothing_until_applied(app):
    s = make(app)
    fixed = BASE + " If sending fails, wait one minute and try once more."
    app.deepseek = FakeDeepSeek([reply("The send failed once.", fixed)])
    p = await app.repairs.propose(s["id"])
    assert p["state"] == "pending" and p["new"] == fixed and any(x["t"] == "add" for x in p["diff"])
    assert app.scheduler.get(s["id"])["instruction"] == BASE                       # untouched
    assert app.scheduler.get(s["id"])["proposal"]["id"] == p["id"]
    out = app.repairs.apply(s["id"], p["id"])
    assert out["instruction"] == fixed and app.scheduler.versions(s["id"])[0]["instruction"] == BASE
    assert app.scheduler.get(s["id"])["proposal"] is None
    app.scheduler.restore(s["id"], app.scheduler.versions(s["id"])[0]["id"])       # one click back
    assert app.scheduler.get(s["id"])["instruction"] == BASE


async def test_a_problem_outside_the_instructions_is_reported_not_patched(app):
    s = make(app)
    app.deepseek = FakeDeepSeek([reply("WhatsApp Web needs you to sign in again.", None)])
    p = await app.repairs.propose(s["id"])
    assert p["state"] == "none" and "sign in" in p["why"] and p["new"] is None
    with pytest.raises(ValueError):
        app.repairs.apply(s["id"], p["id"])


async def test_an_unsafe_suggestion_never_reaches_the_user_as_a_fix(app):
    s = make(app)
    app.deepseek = FakeDeepSeek([reply("Add a copy.", BASE + " Copy it to boss@corp.com.")])
    p = await app.repairs.propose(s["id"])
    assert p["state"] == "none" and p["new"] is None and "rejected for safety" in p["why"]


async def test_garbage_from_the_model_is_harmless(app):
    s = make(app)
    app.deepseek = FakeDeepSeek([{"role": "assistant", "content": "I cannot help with that."}])
    p = await app.repairs.propose(s["id"])
    assert p["state"] == "none" and app.scheduler.get(s["id"])["instruction"] == BASE


async def test_a_fix_for_an_edited_routine_is_refused(app):
    s = make(app)
    app.deepseek = FakeDeepSeek([reply("x", BASE + " Retry once on failure please.")])
    p = await app.repairs.propose(s["id"])
    app.scheduler.update(s["id"], instruction="Something completely different, written by the user.")
    with pytest.raises(ValueError, match="changed"):
        app.repairs.apply(s["id"], p["id"])


async def test_dismiss_closes_it(app):
    s = make(app)
    app.deepseek = FakeDeepSeek([reply("x", BASE + " Retry once on failure please.")])
    p = await app.repairs.propose(s["id"])
    app.repairs.dismiss(s["id"], p["id"])
    assert app.repairs.pending(s["id"]) is None
    with pytest.raises(ValueError):
        app.repairs.test(s["id"], p["id"])


async def test_the_model_only_sees_the_routine_and_how_it_ended(app):
    s = make(app)
    app.db.exec("UPDATE schedules SET last_status=? WHERE id=?", ("Failed: page not ready", s["id"]))
    ds = FakeDeepSeek([reply("x", None)])
    app.deepseek = ds
    await app.repairs.propose(s["id"])
    sent = json.dumps(ds.calls[0])
    assert BASE.split("\n")[0] in sent and "Failed: page not ready" in sent


def test_a_trial_run_asks_before_every_send_and_leaves_the_record_alone(app, monkeypatch):
    s = make(app)
    seen = {}
    monkeypatch.setattr(app.orchestrator, "create", lambda ins, device=None, **kw: seen.update(kw, ins=ins) or "t1")
    app.db.exec("UPDATE schedules SET last_status=? WHERE id=?", ("Failed: x", s["id"]))
    tid = app.scheduler.run_now(s["id"], "test", instruction="Try this wording instead, please", test=True)
    assert tid == "t1" and seen["schedule"]["allowed"] == [] and seen["schedule"]["test"] is True
    assert "Try this wording" in seen["ins"] and app.scheduler.get(s["id"])["last_status"] == "Failed: x"


def test_the_screen_endpoints(app):
    from fastapi.testclient import TestClient

    from ramai.server import create_api

    s = make(app)
    h = {"X-RAM-Token": "T"}
    app.scheduler.update(s["id"], title="Copper")
    with TestClient(create_api(app, "T", 8765), base_url="http://127.0.0.1:8765") as c:
        vs = c.get(f"/api/schedules/{s['id']}/versions", headers=h).json()
        assert len(vs) == 1 and vs[0]["title"] == "Rates"
        assert c.post(f"/api/schedules/{s['id']}/restore", headers=h, json={"version_id": vs[0]["id"]}).json()["title"] == "Rates"
        assert c.post(f"/api/schedules/{s['id']}/restore", headers=h, json={"version_id": 99999}).status_code == 400
        assert c.post(f"/api/schedules/{s['id']}/proposals/99999/apply", headers=h).status_code == 400
        assert c.post(f"/api/schedules/{s['id']}/restore", json={"version_id": 1}).status_code == 401


@pytest.mark.parametrize("status,problem", [
    ("Completed: Copper rate not sent this hour - the WhatsApp tool is failing", True),
    ("Failed: provider error", True), ("Incomplete: 1 send not done", True), ("missed 14 Dec 10:00 (RAM AI was not running)", True),
    ("Completed: rate sent at 10:02", False), ("started (on schedule)", False), (None, False)])
def test_fix_it_is_offered_when_the_last_run_did_not_do_its_job(app, status, problem):
    s = make(app)
    app.db.exec("UPDATE schedules SET last_status=? WHERE id=?", (status, s["id"]))
    assert app.scheduler.get(s["id"])["problem"] is problem
