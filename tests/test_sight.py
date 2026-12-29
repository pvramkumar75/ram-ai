"""Pictures of the work window: who may see them, what is in them, and when they are taken."""
import json
from types import SimpleNamespace as N

import pytest

from ramai import look, sight, view
from ramai.policy import PolicyError


def allow(app, main="sarvam", model="deepseekv4.1-flash-1017"):
    app.secrets.set("sarvam", "sk-sarvam-test-1234567")
    app.settings.update_user({"llm_provider": "sarvam", "sarvam_model": model, "vision": {"enabled": True, "consent": True, "main": main}})


def test_off_until_allowed_and_only_for_the_provider_that_was_allowed(app):
    assert not app.vision.ready()[0]
    app.secrets.set("sarvam", "sk-sarvam-test-1234567")
    app.settings.update_user({"llm_provider": "sarvam", "sarvam_model": "gemma4", "vision": {"enabled": True, "consent": True}})
    assert not app.vision.ready()[0]                        # ticking the old boxes does not pick the main AI
    allow(app)
    assert app.vision.ready() == (True, "")
    app.settings.update_user({"vision": {"consent": False}})
    assert not app.vision.ready()[0]
    allow(app)
    app.secrets.set("openai", "sk-openai-test-123456")
    app.settings.update_user({"llm_provider": "openai", "openai_model": "gpt-6-luna"})
    ok, why = app.vision.ready()                            # another provider: not allowed yet
    assert not ok and "Sarvam" in why
    allow(app, model="glm5.3")                              # a model that cannot see
    assert "cannot see pictures" in app.vision.ready()[1]


async def test_pictures_go_to_the_main_provider_in_order(app, monkeypatch):
    from ramai import providers

    sent = []

    async def fake_post(c, url, headers, payload, retries=3, **kw):
        sent.append((url, headers, payload))
        return {"choices": [{"message": {"content": "ok"}}], "usage": {"prompt_tokens": 700, "completion_tokens": 9}}

    monkeypatch.setattr(providers, "_post_with_retry", fake_post)
    allow(app)
    assert await app.vision.ask([b"one", b"two"], "what?") == "ok"
    url, headers, payload = sent[0]
    kinds = [p["type"] for p in payload["messages"][0]["content"]]
    assert url == "https://api.sarvam.ai/v2/chat/completions" and "api-subscription-key" in headers and kinds == ["text", "image_url", "image_url"]
    assert app.deepseek.usage["prompt_tokens"] == 700       # counted with the rest of the usage


def test_other_apps_over_the_window_are_hidden_but_its_own_dialogs_and_windows_panels_are_not(monkeypatch):
    who = {1: (10, "Work", "Work app"), 2: (10, "#32770", "Save as"), 3: (20, "Chrome_WidgetWin_1", "WhatsApp"),
           4: (30, "Windows.UI.Core.CoreWindow", "Quick settings"), 5: (30, "Windows.UI.Core.CoreWindow", "New notification")}
    monkeypatch.setattr(view, "_pid", lambda h: who[h][0])
    monkeypatch.setattr(view, "_class", lambda h: who[h][1])
    monkeypatch.setattr(view, "title_of", lambda h: who[h][2])
    monkeypatch.setattr(sight.uia, "is_ramai_window", lambda h: h == 6)
    assert [sight.must_hide(w, 1) for w in (2, 3, 4, 5, 6)] == [False, True, False, True, True]


def test_excluded_and_missing_windows_are_never_pictured(app, monkeypatch):
    ctx = N(app=app, scratch={})
    monkeypatch.setattr(look, "work_window", lambda c: 1)
    monkeypatch.setattr(sight.uia, "is_ramai_window", lambda h: False)
    monkeypatch.setattr(sight.uia, "window_title", lambda h: "Demo Bank - Sign in")
    with pytest.raises(PolicyError, match="excluded"):
        sight.take(ctx)
    monkeypatch.setattr(look, "work_window", lambda c: 0)
    with pytest.raises(PolicyError, match="No app window"):
        sight.take(ctx)


def test_when_a_picture_is_taken_by_itself():
    ctx = N(scratch={})
    full, empty = {"lines": ["a", "b", "c", "d"]}, {"lines": []}
    assert sight.needed(ctx, "click", full, {"changed": True}) == ""
    assert sight.needed(ctx, "click", full, {"changed": False}) == ""
    assert "changed nothing" in sight.needed(ctx, "hotkey", full, {"changed": False})
    assert sight.needed(ctx, "click", full, {"changed": False}) == ""                 # starts counting again
    assert "readable text" in sight.needed(ctx, "launch_app", empty, {"changed": True})
    assert sight.needed(ctx, "launch_app", None, {"changed": True}) == ""             # chats, mail, excluded apps: no text, no picture
    ctx.scratch["auto_pictures"] = sight.AUTO_PER_TASK
    assert sight.needed(ctx, "launch_app", empty, {}) == ""


def test_points_are_turned_into_screen_points_and_guesses_dropped():
    shot = {"rect": (100, 50, 1380, 770), "size": (640, 360), "over": ["Quick settings"]}
    d = sight.parse('Sure:\n```json\n{"seen": "a list", "problem": "", "targets": [{"what": "Send", "x": 320, "y": 180}, {"what": "x", "x": 900, "y": 5}, {"what": "bad"}]}\n```')
    out = sight.on_screen(d, shot, True)
    assert out["targets"] == ["Send @740,410"] and out["windows_on_top"] == ["Quick settings"] and "problem" not in out
    assert "targets" not in sight.on_screen(d, shot, False)
    assert sight.parse("just words, no JSON")["seen"] == "just words, no JSON"


async def test_seeing_is_noted_limited_and_can_be_paused(app, monkeypatch):
    allow(app)
    asked = []

    async def ask(jpegs, text, seconds=45):
        asked.append((len(jpegs), text))
        return json.dumps({"seen": "a page", "targets": [{"what": "OK", "x": 10, "y": 10}]})

    monkeypatch.setattr(app.vision, "ask", ask)
    shot = {"jpeg": b"x", "size": (100, 100), "rect": (0, 0, 200, 200), "title": "Demo page", "hwnd": 1, "over": []}
    monkeypatch.setattr(sight, "take", lambda ctx, side=0: dict(shot))
    monkeypatch.setattr(look, "work_window", lambda c: 1)
    monkeypatch.setattr(look, "points_valid", lambda c: True)
    monkeypatch.setattr(view, "rect", lambda h: (0, 0, 200, 200))
    app.db.exec("INSERT INTO tasks(id,instruction,state,created,updated) VALUES('T1','open the demo page','Running',0,0)")
    ctx = N(app=app, scratch={"frames": [dict(shot), dict(shot, hwnd=2)]}, task_id="T1", device="PC")
    out = await sight.see(ctx, "where is OK?", "two actions in a row changed nothing", auto=True)
    assert out["targets"] == ["OK @20,20"] and asked[0][0] == 2 and "open the demo page" in asked[0][1]     # earlier picture of the same window only
    row = app.db.one("SELECT data FROM audit WHERE task_id='T1' AND event='thought'")
    assert "Demo page" in row["data"] and "Sarvam" in row["data"]
    app.screenshot_sharing = False
    with pytest.raises(PolicyError, match="paused"):
        await sight.see(ctx, "again")
    app.screenshot_sharing = True
    ctx.scratch["pictures"] = sight.PER_TASK
    with pytest.raises(PolicyError, match="already used"):
        await sight.see(ctx, "again")
    assert len(asked) == 1


def test_a_partly_covering_app_is_black_in_the_picture_that_is_sent(app, monkeypatch):
    import io

    import mss
    from PIL import Image

    rects = {1: (0, 0, 1000, 600), 2: (600, 100, 900, 400), 3: (0, 0, 200, 100)}     # 2 = another app, 3 = the app's own dialog

    class Screen:
        monitors = [None, {"left": 0, "top": 0, "width": 1000, "height": 600}]
        __enter__ = lambda s: s
        __exit__ = lambda s, *a: False
        grab = lambda s, box: N(size=(1000, 600), bgra=b"\xff\xff\xff\xff" * 600000)

    monkeypatch.setattr(mss, "mss", Screen)
    monkeypatch.setattr(look, "work_window", lambda c: 1)
    monkeypatch.setattr(sight, "above", lambda h: [2, 3])
    monkeypatch.setattr(view, "rect", lambda h: rects[h])
    monkeypatch.setattr(view, "_pid", lambda h: {1: 10, 2: 20, 3: 10}[h])
    monkeypatch.setattr(view, "_class", lambda h: "App")
    monkeypatch.setattr(view, "title_of", lambda h: {1: "Demo", 2: "Private chat", 3: "Open"}[h])
    monkeypatch.setattr(sight.uia, "is_ramai_window", lambda h: False)
    monkeypatch.setattr(sight.uia, "window_title", lambda h: "Demo")
    monkeypatch.setattr(sight.uia, "user32", N(IsIconic=lambda h: False))
    s = sight.take(N(app=app, scratch={}))
    im = Image.open(io.BytesIO(s["jpeg"])).convert("L")
    assert max(im.getpixel((x, y)) for x in (610, 750, 890) for y in (110, 250, 390)) < 12
    assert im.getpixel((100, 50)) > 240 and im.getpixel((500, 500)) > 240 and s["over"] == ["Private chat"]


async def test_an_empty_answer_is_said_and_not_passed_on(app, monkeypatch):
    from ramai import providers

    async def fake_post(c, url, headers, payload, retries=3, **kw):
        return {"choices": [{"finish_reason": "length", "message": {"content": None}}]}

    monkeypatch.setattr(providers, "_post_with_retry", fake_post)
    allow(app)
    with pytest.raises(providers.ProviderError, match="no answer"):
        await app.vision.ask([b"x"], "what?")
