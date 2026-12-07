"""Web search: Tavily when a key is saved, a relevance-checked built-in search otherwise, never junk passed on as results."""
import json

import pytest

from ramai.engine import ToolContext
from ramai.policy import PolicyError
from ramai.tools import web

JUNK = [{"title": "PDF to WORD | Convert PDF to Word online for free", "url": "https://example.com/pdf", "snippet": "Convert PDF to editable Word"},
        {"title": "WhatsApp Web", "url": "https://web.whatsapp.com", "snippet": ""}]
GOOD = [{"title": "LME Copper official prices", "url": "https://metals.example/lme-copper", "snippet": "Copper cash settlement 12,290 USD/t"}]


def test_unrelated_results_are_dropped():
    assert web.relevant("LME copper price today", JUNK + GOOD) == GOOD
    assert web.relevant("LME copper price today", JUNK) == []
    assert web.relevant("the of and", JUNK) == JUNK                       # nothing meaningful to check against


async def run(app, args):
    out, ok = await app.executor.execute(ToolContext(app, "t", "d"), "web_search", json.dumps(args))
    return json.loads(out.split("\n", 1)[1].rsplit("\n", 1)[0]) if ok else out, ok


async def test_tavily_is_used_when_a_key_is_saved(app, monkeypatch):
    app.secrets.set("tavily", "tvly-test-0000000000")
    seen = {}

    async def fake_post(path, body, key, timeout=30):
        seen.update(path=path, body=body, key=key)
        return {"answer": "Copper is about 12,290 USD/t.", "results": [{"title": "LME copper", "url": "https://x/lme", "content": "12,290"}]}

    monkeypatch.setattr(web, "_tavily_post", fake_post)
    out, ok = await run(app, {"query": "LME copper price"})
    assert ok and out["result"]["source"] == "Tavily" and out["result"]["answer"].startswith("Copper")
    assert seen["path"] == "/search" and seen["key"] == "tvly-test-0000000000" and seen["body"]["search_depth"] == "basic"
    await run(app, {"query": "LME copper price", "deep": True})
    assert seen["body"]["search_depth"] == "advanced"


async def test_tavily_trouble_falls_back_and_says_so(app, monkeypatch):
    app.secrets.set("tavily", "tvly-test-0000000000")

    async def limit(*a, **k):
        raise PolicyError("Tavily: this month's allowance is used up (see app.tavily.com).")

    async def builtin(q, n):
        return GOOD

    monkeypatch.setattr(web, "_tavily_post", limit)
    monkeypatch.setattr(web, "builtin_search", builtin)
    out, ok = await run(app, {"query": "LME copper price"})
    assert ok and "allowance is used up" in out["result"]["source"] and out["result"]["results"] == GOOD


async def test_no_relevant_results_is_an_honest_failure(app, monkeypatch):
    async def none(q, n):
        return []

    monkeypatch.setattr(web, "builtin_search", none)
    out, ok = await run(app, {"query": "LME copper price"})
    assert not ok and "no relevant results" in out and "Tavily key" in out


async def test_script_built_pages_are_read_through_tavily(app, monkeypatch):
    app.secrets.set("tavily", "tvly-test-0000000000")

    async def thin(a):
        return {"url": a.url, "title": "App", "chars": 20, "text": "Loading..."}

    async def extract(key, url):
        return "Full article text " * 40

    monkeypatch.setattr(web, "_plain_fetch", thin)
    monkeypatch.setattr(web, "tavily_extract", extract)
    out, ok = await ToolContext(app, "t", "d").app.executor.execute(ToolContext(app, "t", "d"), "web_fetch", '{"url": "https://example.com/app"}')
    assert ok and "Tavily extract" in out and "Full article text" in out


async def test_private_addresses_stay_blocked(app):
    out, ok = await app.executor.execute(ToolContext(app, "t", "d"), "web_fetch", '{"url": "http://192.168.1.10/admin"}')
    assert not ok and "private" in out.lower()


def test_tavily_key_can_be_saved_through_settings_only_as_a_secret(app):
    from fastapi.testclient import TestClient

    from ramai.server import create_api

    h = {"X-RAM-Token": "T"}
    with TestClient(create_api(app, "T", 8765), base_url="http://127.0.0.1:8765") as c:
        assert c.post("/api/secrets/tavily", headers=h, json={"value": "tvly-abc-123456"}).status_code == 200
        st = c.get("/api/status", headers=h).json()["settings"]
        assert st["secrets_set"]["tavily"] is True and "tvly-abc-123456" not in json.dumps(st)
        assert c.delete("/api/secrets/tavily", headers=h).status_code == 200
        assert c.post("/api/web/test", headers=h).json()["ok"] is False
