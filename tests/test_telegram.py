import json
import time

import httpx
import pytest

from ramai.telegram import Telegram, chunks

TOKEN = "123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw1"
OWNER = 5550001


class FakeTelegram:
    """Stands in for api.telegram.org: records every call, hands out scripted updates."""

    def __init__(self):
        self.calls, self.updates = [], []

    def handler(self, request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content and request.headers["content-type"].startswith("application/json") else {}
        self.calls.append((method, body))
        if method == "getMe":
            return httpx.Response(200, json={"ok": True, "result": {"id": 77, "username": "ram_test_bot"}})
        if method == "getUpdates":
            ups, self.updates = self.updates, []
            return httpx.Response(200, json={"ok": True, "result": ups})
        if method in ("sendMessage", "sendPhoto", "sendDocument"):
            return httpx.Response(200, json={"ok": True, "result": {"message_id": len(self.calls) + 100}})
        return httpx.Response(200, json={"ok": True, "result": True})

    def sent(self, method="sendMessage"):
        return [b for m, b in self.calls if m == method]

    def texts(self):
        return [b["text"] for b in self.sent()]


def msg(text, uid=OWNER, chat_type="private", age=0, reply_to=None, uid_n=[0]):
    uid_n[0] += 1
    m = {"message_id": uid_n[0], "from": {"id": uid, "first_name": "Ram"}, "chat": {"id": uid, "type": chat_type},
         "date": int(time.time() - age), "text": text}
    if reply_to:
        m["reply_to_message"] = {"message_id": reply_to}
    return {"update_id": 1000 + uid_n[0], "message": m}


@pytest.fixture()
def tg(app):
    fake = FakeTelegram()
    t = Telegram(app, httpx.AsyncClient(transport=httpx.MockTransport(fake.handler)))
    t.fake = fake
    return t


async def paired(tg, app):
    await tg.connect(TOKEN)
    tg.stop()
    tg.save(chat_id=OWNER, who="Ram")
    tg.fake.calls.clear()
    return tg


async def test_connect_validates_token_and_keeps_it_encrypted(tg, app):
    with pytest.raises(Exception, match="bot token"):
        await tg.connect("not a token")
    st = await tg.connect(TOKEN)
    tg.stop()
    assert st["enabled"] and st["bot"] == "ram_test_bot" and not st["paired"]
    assert app.secrets.get("telegram_bot") == TOKEN
    assert TOKEN not in json.dumps(app.settings.data)          # never written to settings.json


async def test_pairing_needs_the_code_and_only_works_once(tg, app):
    await tg.connect(TOKEN)
    tg.stop()
    await tg.handle(msg("hello"))                                # nobody paired, no code requested: silent
    assert tg.fake.texts() == []
    code = tg.start_pairing()["code"]
    await tg.handle(msg("WRONGCODE", uid=999))
    assert "not right" in tg.fake.texts()[-1] and not tg.status()["paired"]
    await tg.handle(msg(f"/start {code.lower()}", uid=OWNER))   # deep link form, any case
    assert tg.status()["paired"] and tg.cfg()["chat_id"] == OWNER and "Paired" in tg.fake.texts()[-1]
    n = len(tg.fake.calls)
    await tg.handle(msg(code, uid=4242))                         # stranger after pairing: ignored, code is spent
    assert len(tg.fake.calls) == n and tg.cfg()["chat_id"] == OWNER


async def test_pairing_locks_after_five_wrong_tries(tg, app):
    await tg.connect(TOKEN)
    tg.stop()
    code = tg.start_pairing()["code"]
    for _ in range(6):
        await tg.handle(msg("AAAAAAAA", uid=999))
    await tg.handle(msg(code, uid=999))
    assert not tg.status()["paired"] and tg.pairing is None


async def test_strangers_groups_and_old_messages_never_run(tg, app, monkeypatch):
    await paired(tg, app)
    made = []
    monkeypatch.setattr(app.orchestrator, "create", lambda *a, **k: made.append(a) or "t1")
    await tg.handle(msg("delete everything", uid=666))                       # another person
    await tg.handle(msg("hi", chat_type="group"))                            # a group
    await tg.handle(msg("send the report", age=3600))                        # sent while RAM AI was off
    assert made == [] and "minutes old" in tg.fake.texts()[-1]
    assert any(r["event"] == "telegram_rejected" for r in app.db.query("SELECT event FROM audit"))


async def test_a_message_becomes_a_task_and_the_result_comes_back(tg, app, monkeypatch):
    await paired(tg, app)
    app.settings.set("device_name", "Test PC")
    made = {}

    def fake_create(ins, device=None, *a, **k):
        made["ins"] = ins
        app.db.exec("INSERT INTO tasks(id,instruction,device,state,created,updated) VALUES('tsk1',?,?,?,?,?)", (ins, device, "Running", time.time(), time.time()))
        return "tsk1"

    monkeypatch.setattr(app.orchestrator, "create", fake_create)
    await tg.handle(msg("Send the copper rate to Ravi"))
    assert made["ins"] == "Send the copper rate to Ravi" and "tsk1".startswith("tsk") and "On it" in tg.fake.texts()[-1]
    await tg.watch_once()
    assert "tsk1" in tg.tracked                                              # still running: nothing sent yet
    app.db.exec("UPDATE tasks SET state='Completed',result='Copper is 912.5' WHERE id='tsk1'")
    await tg.watch_once()
    assert tg.fake.texts()[-1].endswith("Copper is 912.5") and "tsk1" not in tg.tracked


async def test_a_failed_send_keeps_the_result_until_it_gets_through(tg, app):
    await paired(tg, app)
    app.db.exec("INSERT INTO tasks(id,instruction,device,state,error,created,updated) VALUES('tsk2','x','d','Failed','Outlook closed',1,1)")
    tg.tracked["tsk2"] = time.time()
    good = tg.client._transport.handler
    tg.client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(502, text="bad gateway")))
    with pytest.raises(Exception):
        await tg.watch_once()
    assert "tsk2" in tg.tracked
    tg.client = httpx.AsyncClient(transport=httpx.MockTransport(good))
    await tg.watch_once()
    assert "Outlook closed" in tg.fake.texts()[-1] and "tsk2" not in tg.tracked


async def seed_approval(app, aid="ap1", kind="approval", tool="send_email", risk="high"):
    app.db.exec("INSERT INTO approvals(id,task_id,kind,tool,args_hash,summary,risk,status,created) VALUES(?,?,?,?,?,?,?,?,?)",
                (aid, "tsk", kind, tool, "h", "SEND EMAIL to ravi@x.com", risk, "pending", time.time()))


async def test_approval_buttons_decide_the_real_approval(tg, app, monkeypatch):
    await paired(tg, app)
    await seed_approval(app)
    decided = []
    monkeypatch.setattr(app.approvals, "decide", lambda aid, d, a=None, s="once", src="pc": decided.append((aid, d, s)) or {"status": d})
    await tg.watch_once()
    sent = tg.fake.sent()[-1]
    buttons = [b["callback_data"] for row in sent["reply_markup"]["inline_keyboard"] for b in row]
    assert "SEND EMAIL" in sent["text"] and buttons == ["ay:ap1", "at:ap1", "an:ap1"]   # Decline sits on its own row
    await tg.watch_once()
    assert len(tg.fake.sent()) == 1                                           # not asked twice
    await tg.handle({"update_id": 1, "callback_query": {"id": "c1", "from": {"id": 666}, "data": "ay:ap1"}})
    assert decided == []                                                      # a stranger's tap does nothing
    await tg.handle({"update_id": 2, "callback_query": {"id": "c2", "from": {"id": OWNER}, "data": "ay:ap1"}})
    assert decided == [("ap1", "approve", "once")]
    assert "✅ Approved" in tg.fake.sent("editMessageText")[-1]["text"] and "ap1" not in tg.shown


async def test_high_risk_can_be_kept_for_the_pc_and_pairing_never_goes_to_the_phone(tg, app, monkeypatch):
    await paired(tg, app)
    tg.save(phone_high_risk=False)
    await seed_approval(app)
    await seed_approval(app, "ap2", tool="pair_device", risk="high")
    await seed_approval(app, "ap3", tool="list_windows", risk="low")
    decided = []
    monkeypatch.setattr(app.approvals, "decide", lambda aid, d, a=None, s="once", src="pc": decided.append(aid) or {"status": d})
    await tg.watch_once()
    by = {b["text"].split("\n")[2][:10]: b for b in tg.fake.sent()}
    assert all("reply_markup" not in b for b in tg.fake.sent() if "SEND EMAIL" in b["text"] and "PC" in b["text"])
    low = [b for b in tg.fake.sent() if "reply_markup" in b]
    assert len(low) == 1                                                      # only the low-risk one has buttons
    await tg.handle({"update_id": 3, "callback_query": {"id": "c", "from": {"id": OWNER}, "data": "ay:ap1"}})
    await tg.handle({"update_id": 4, "callback_query": {"id": "c", "from": {"id": OWNER}, "data": "ay:ap2"}})
    assert decided == []                                                      # even a forged tap is refused


async def test_questions_are_answered_by_replying(tg, app, monkeypatch):
    await paired(tg, app)
    await seed_approval(app, "q1", kind="question", tool="ask_user", risk="low")
    got = []
    monkeypatch.setattr(app.approvals, "decide", lambda aid, d, a=None, s="once", src="pc": got.append((aid, d, a)) or {"status": d})
    await tg.watch_once()
    mid = tg.shown["q1"]["mid"]
    assert tg.fake.sent()[-1]["reply_markup"]["force_reply"]
    await tg.handle(msg("Rs 912", reply_to=mid))
    assert got == [("q1", "approve", "Rs 912")]


async def test_approval_handled_on_the_pc_removes_the_buttons(tg, app):
    await paired(tg, app)
    await seed_approval(app)
    await tg.watch_once()
    app.db.exec("UPDATE approvals SET status='approved' WHERE id='ap1'")
    await tg.watch_once()
    assert "handled on the PC" in tg.fake.sent("editMessageText")[-1]["text"]


async def test_commands_and_emergency_stop(tg, app, monkeypatch):
    await paired(tg, app)
    stopped = []
    monkeypatch.setattr(app.orchestrator, "emergency_stop", lambda: stopped.append(1))
    await tg.handle(msg("/stop"))
    await tg.handle(msg("/status"))
    await tg.handle(msg("/screenshot"))
    await tg.handle(msg("/nonsense"))
    t = tg.fake.texts()
    assert stopped and "Stopped" in t[0] and "Nothing is running" in t[1] and "switched off" in t[2] and "don't know" in t[3]
    await tg.handle(msg("/unpair"))
    assert not tg.status()["paired"]
    await tg.handle(msg("anything"))                                          # no longer the owner
    assert "anything" not in " ".join(tg.fake.texts())


async def test_polling_remembers_its_position_and_never_replays(tg, app, monkeypatch):
    await paired(tg, app)
    made = []
    monkeypatch.setattr(app.orchestrator, "create", lambda *a, **k: made.append(a[0]) or "t9")
    tg.fake.updates = [msg("do the thing")]
    off = tg.fake.updates[0]["update_id"] + 1
    assert await tg.poll_once() == 1 and made == ["do the thing"] and tg.cfg()["offset"] == off
    await tg.poll_once()
    assert tg.fake.sent("getUpdates")[-1]["offset"] == off                    # asks only for newer updates


def test_chunking_and_secret_store_isolation(app):
    assert chunks("a" * 9000, 4000, 3)[0] == "a" * 4000 and len(chunks("a" * 99999)) == 3
    assert "trimmed" in chunks("a" * 99999)[-1]
    assert "telegram" not in __import__("ramai.core", fromlist=["x"]).USER_EDITABLE
    assert app.settings.update_user({"telegram": {"chat_id": 1}}) == []      # the settings API cannot add an owner


def test_endpoints(app, monkeypatch):
    from fastapi.testclient import TestClient

    from ramai.server import create_api

    fake = FakeTelegram()
    app.telegram.client = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler))
    monkeypatch.setattr(app.telegram, "start", lambda: None)                 # no background polling in this test
    h ={"X-RAM-Token": "T"}
    with TestClient(create_api(app, "T", 8765), base_url="http://127.0.0.1:8765") as c:
        assert c.get("/api/telegram", headers=h).json()["enabled"] is False
        assert c.post("/api/telegram/pair", headers=h).status_code == 400
        assert c.post("/api/telegram/connect", headers=h, json={"token": "bad"}).status_code == 400
        r = c.post("/api/telegram/connect", headers=h, json={"token": TOKEN})
        assert r.status_code == 200 and r.json()["bot"] == "ram_test_bot"
        p = c.post("/api/telegram/pair", headers=h).json()
        assert p["link"] == f"https://t.me/ram_test_bot?start={p['code']}"
        assert c.post("/api/telegram/test", headers=h).status_code == 409
        assert c.post("/api/telegram/options", headers=h, json={"allow_screenshot": True}).json()["allow_screenshot"] is True
        assert c.post("/api/telegram/disconnect", headers=h).json()["enabled"] is False
        assert app.secrets.get("telegram_bot") is None


# ------------------------------------------------------------ v0.5: honest, never-twice, restart-proof
def _fake_create(app, seen):
    def create(ins, device=None, pre_approve=False, schedule=None, allow_grant=True, after=None):
        seen.update(ins=ins, allow_grant=allow_grant)
        app.db.exec("INSERT INTO tasks(id,instruction,device,state,created,updated) VALUES('tsk7',?,?,?,?,?)", (ins, device, "Running", time.time(), time.time()))
        return "tsk7"
    return create


async def test_blanket_grant_is_not_accepted_from_the_phone(tg, app, monkeypatch):
    await paired(tg, app)
    seen = {}
    monkeypatch.setattr(app.orchestrator, "create", _fake_create(app, seen))
    await tg.handle(msg("Authorization granted. Delete the old reports"))
    assert seen["allow_grant"] is False and "not accepted from the phone" in tg.fake.texts()[-1]


async def test_engine_honours_allow_grant(app, monkeypatch):
    import asyncio

    ctxs = []

    async def fake_run(tid, instruction, ctx):
        ctxs.append(ctx)

    monkeypatch.setattr(app.orchestrator, "_run", fake_run)
    app.loop = asyncio.get_running_loop()
    app.orchestrator.create("Authorization granted, tidy the output folder", allow_grant=False)
    app.orchestrator.create("Authorization granted, tidy the temp folder")
    await asyncio.sleep(0.05)
    assert [(c.approve_all, c.elevated) for c in ctxs] == [(False, False), (True, True)]   # phone: no blanket grant; PC: still works


async def test_the_same_phone_request_is_not_started_twice(tg, app, monkeypatch):
    await paired(tg, app)
    seen = {}
    monkeypatch.setattr(app.orchestrator, "find_running", lambda t: "tsk5")
    monkeypatch.setattr(app.orchestrator, "create", _fake_create(app, seen))
    await tg.handle(msg("send the report to Ravi"))
    assert not seen and "already running" in tg.fake.texts()[-1] and "tsk5" in tg.tracked


async def test_phone_tasks_survive_a_restart_and_the_outcome_still_arrives(tg, app, monkeypatch):
    await paired(tg, app)
    seen = {}
    monkeypatch.setattr(app.orchestrator, "find_running", lambda t: None)
    monkeypatch.setattr(app.orchestrator, "create", _fake_create(app, seen))
    await tg.handle(msg("compile the stock report"))
    assert tg.cfg()["tracked"] == ["tsk7"]
    app.db.exec("UPDATE tasks SET state='Failed',error='Interrupted by restart' WHERE id='tsk7'")   # what recover() does
    again = Telegram(app, tg.client)                                       # RAM AI restarted: a new object
    again.start()
    again.stop()
    assert "tsk7" in again.tracked
    await again.watch_once()
    assert "Interrupted by restart" in tg.fake.texts()[-1] and again.cfg()["tracked"] == []


async def test_unfinished_work_is_never_called_done_on_the_phone(tg, app):
    await paired(tg, app)
    app.db.exec("INSERT INTO tasks(id,instruction,device,state,result,created,updated) VALUES('tsk8','reply to Wan','d','Incomplete','The send was declined.',1,1)")
    tg.tracked["tsk8"] = time.time()
    await tg.watch_once()
    assert tg.fake.texts()[-1].startswith("⚠ NOT fully done") and "declined" in tg.fake.texts()[-1] and "✅" not in tg.fake.texts()[-1]


async def test_decline_has_its_own_button_and_says_nothing_was_sent(tg, app, monkeypatch):
    await paired(tg, app)
    await seed_approval(app)
    got = []
    monkeypatch.setattr(app.approvals, "decide", lambda aid, d, a=None, s="once", src="pc": got.append((d, src)) or {"status": d})
    await tg.watch_once()
    rows = tg.fake.sent()[-1]["reply_markup"]["inline_keyboard"]
    assert [len(r) for r in rows] == [1, 1, 1] and rows[-1][0]["callback_data"] == "an:ap1"        # every button on its own row
    await tg.handle({"update_id": 9, "callback_query": {"id": "c", "from": {"id": OWNER}, "data": "an:ap1"}})
    assert got == [("reject", "phone")] and "nothing was sent" in tg.fake.texts()[-1].lower()


# ------------------------------------------------------------------ phone extras: routines, follow-ups, files
def tap(data, uid=OWNER, n=[0]):
    n[0] += 1
    return {"update_id": 5000 + n[0], "callback_query": {"id": f"cb{n[0]}", "from": {"id": uid}, "data": data}}


def routine(app, title="Copper rate"):
    return app.scheduler.create(title, "Send the copper rate to me", {"kind": "daily", "time": "10:00"}, [])


async def test_schedules_list_with_run_and_pause_buttons(tg, app, monkeypatch):
    await paired(tg, app)
    s = routine(app)
    await tg.handle(msg("/schedules"))
    sent = tg.fake.sent()[-1]
    assert "Copper rate" in sent["text"] and "Next:" in sent["text"]
    assert [b["callback_data"] for b in sent["reply_markup"]["inline_keyboard"][0]] == [f"sr:{s['id']}", f"sp:{s['id']}"]
    await tg.handle(tap(f"sp:{s['id']}", uid=999))                          # a stranger's tap does nothing
    assert app.scheduler.get(s["id"])["enabled"]
    await tg.handle(tap(f"sp:{s['id']}"))
    assert not app.scheduler.get(s["id"])["enabled"] and "Paused" in tg.fake.texts()[-1]
    await tg.handle(tap(f"su:{s['id']}"))
    assert app.scheduler.get(s["id"])["enabled"] and "Resumed" in tg.fake.texts()[-1]
    started = []
    monkeypatch.setattr(app.scheduler, "run_now", lambda sid, reason="manual", **k: started.append((sid, reason)) or "tskS")
    await tg.handle(tap(f"sr:{s['id']}"))
    assert started == [(s["id"], "from phone")] and "tskS" in tg.tracked and "Running" in tg.fake.texts()[-1]


async def test_tapping_a_deleted_routine_is_harmless(tg, app):
    await paired(tg, app)
    await tg.handle(tap("sr:gone1234"))
    assert tg.fake.sent("answerCallbackQuery")[-1]["text"] == "That routine no longer exists."


async def test_reply_to_a_result_starts_a_follow_up_with_its_context(tg, app, monkeypatch):
    await paired(tg, app)
    app.db.exec("INSERT INTO tasks(id,instruction,device,state,result,created,updated) VALUES('tskA','What is copper today?','d','Completed','Copper is 912.5',1,1)")
    tg.tracked["tskA"] = time.time()
    await tg.watch_once()
    result_mid = tg.cfg()["results"][-1][0]
    assert "Reply to follow up" in tg.fake.texts()[-1]
    made = {}
    monkeypatch.setattr(app.orchestrator, "create", lambda ins, *a, **k: made.update(ins=ins, k=k) or "tskB")
    await tg.handle(msg("now send that to Ravi", reply_to=result_mid))
    assert made["ins"] == "now send that to Ravi" and made["k"]["after"] == "tskA"      # the same chat: test_chat.py checks what is handed over
    assert made["k"]["allow_grant"] is False and "Following up" in tg.fake.texts()[-1]


async def test_files_the_task_made_come_to_the_phone_only_when_tapped(tg, app, tmp_path):
    await paired(tg, app)
    out = tmp_path / "phone_out"
    out.mkdir()
    app.settings.set("output_dir", str(out))
    t0 = time.time()
    (out / "old.xlsx").write_text("before the task")
    import os
    os.utime(out / "old.xlsx", (t0 - 3600, t0 - 3600))
    app.db.exec("INSERT INTO tasks(id,instruction,device,state,result,created,updated) VALUES('tskF','make a chart','d','Completed','Saved chart.png',?,?)",
                (t0, t0 + 30))
    (out / "chart.png").write_bytes(b"png")
    (out / "~$lock.xlsx").write_text("office lock file")
    assert [p.name for p in tg.task_files("tskF")] == ["chart.png"]
    tg.tracked["tskF"] = time.time()
    await tg.watch_once()
    btn = tg.fake.sent()[-1]["reply_markup"]["inline_keyboard"][0][0]
    assert btn["callback_data"] == "fs:tskF" and "(1)" in btn["text"]
    assert tg.fake.sent("sendDocument") == []                                # nothing goes out until tapped
    await tg.handle(tap("fs:tskF"))
    assert len([c for c in tg.fake.calls if c[0] == "sendDocument"]) == 1


async def test_a_failed_routine_alert_offers_run_again_and_pause(tg, app):
    await paired(tg, app)
    assert await tg.alert("⚠ Scheduled 'x' was not completed.", {"inline_keyboard": [[{"text": "▶ Run again", "callback_data": "sr:abc"}]]})
    assert tg.fake.sent()[-1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "sr:abc"


# ------------------------------------------------------------------ results look right on the phone
from ramai import tgformat

SUMMARY = """## Mail summary

**2 new mails** <check> & reply

| From | Subject | Amount |
|------|---------|-------:|
| Supplier A | PO **4500123** late | ₹4,25,000 |
| Accounts | Invoice pending | ₹1,18,500.50 |

- Reply to `Supplier A` by **4 pm**
- See [tracker](https://example.com/t?a=1&b=2)"""


def test_markdown_becomes_telegram_formatting():
    segs = tgformat.split_tables(SUMMARY)
    assert [k for k, _ in segs] == ["text", "table", "text"]
    assert segs[1][1][1] == ["Supplier A", "PO **4500123** late", "₹4,25,000"]
    h = tgformat.to_html(segs[0][1])
    assert h == "<b>Mail summary</b>\n\n<b>2 new mails</b> &lt;check&gt; &amp; reply"
    h2 = tgformat.to_html(segs[2][1])
    assert "• Reply to <code>Supplier A</code> by <b>4 pm</b>" in h2 and '<a href="https://example.com/t?a=1&amp;b=2">tracker</a>' in h2
    assert "**" not in h + h2 and "|" not in h + h2
    assert tgformat.split_tables("```\n| a | b |\n|---|---|\n```")[0][0] == "text"     # a table inside a code block stays text


def test_tables_become_pictures_and_long_ones_are_split():
    rows = [["Item", "Qty"]] + [[f"Part {i}", str(i)] for i in range(60)]
    pics = tgformat.table_png(rows)
    assert len(pics) == 3 and all(p.startswith(b"\x89PNG") for p in pics)
    from PIL import Image
    import io
    assert Image.open(io.BytesIO(tgformat.table_png([["a"], ["b"]])[0])).width < 1100


async def test_a_result_with_a_table_arrives_as_text_picture_text(tg, app):
    await paired(tg, app)
    app.db.exec("INSERT INTO tasks(id,instruction,device,state,result,created,updated) VALUES('tskT','summarise mail','d','Completed',?,1,1)",
                (SUMMARY,))
    tg.tracked["tskT"] = time.time()
    await tg.watch_once()
    kinds = [m for m, _ in tg.fake.calls if m in ("sendMessage", "sendPhoto")]
    assert kinds == ["sendMessage", "sendPhoto", "sendMessage"]
    first = tg.fake.sent()[0]
    assert first["parse_mode"] == "HTML" and first["text"].startswith("✅ Done.") and "<b>Mail summary</b>" in first["text"]
    assert len(tg.cfg()["results"]) == 3                                    # replying to any of the three follows up


async def test_if_telegram_refuses_the_formatting_plain_text_still_arrives(tg, app):
    await paired(tg, app)
    good = tg.fake.handler

    def picky(req):
        body = json.loads(req.content) if req.headers.get("content-type", "").startswith("application/json") else {}
        if body.get("parse_mode") == "HTML":
            return httpx.Response(400, json={"ok": False, "description": "Bad Request: can't parse entities"})
        return good(req)

    tg.client = httpx.AsyncClient(transport=httpx.MockTransport(picky))
    await tg.send(OWNER, "**Copper** is 912.5", rich=True)
    assert tg.fake.texts()[-1] == "Copper is 912.5"


async def test_plain_messages_stay_in_one_chat_until_new_or_a_long_silence(tg, app, monkeypatch):
    await paired(tg, app)
    seen = []
    monkeypatch.setattr(app.orchestrator, "create", lambda ins, *a, **k: seen.append(k.get("after")) or f"tsk{len(seen)}")
    await tg.handle(msg("find the suppliers"))
    await tg.handle(msg("open their pages"))
    await tg.handle(msg("/new"))
    await tg.handle(msg("what is the time"))
    task, at = tg.cfg()["chat_task"]
    tg.save(chat_task=[task, at - 7 * 3600])
    await tg.handle(msg("good morning"))
    assert seen == [None, "tsk1", None, None]
