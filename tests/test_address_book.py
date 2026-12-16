"""A name in a mail task: Outlook's own address book first; past mail only to choose between several matches."""
import asyncio
import tempfile
from pathlib import Path
from types import SimpleNamespace

from ramai.core import DB
from ramai.people import People
from ramai.tools import outlook_tools as T
from ramai.tools.outlook_window import parse_ab_row


def test_parse_address_book_rows():
    r = parse_ab_row("Name Satish, Title Manager, Location Hyderabad, Department Purchase, Email Address satish@example.com, Company TPL, Alias satish")
    assert r == {"name": "Satish", "email": "satish@example.com", "title": "Manager", "department": "Purchase", "company": "TPL"}
    r = parse_ab_row("Name Rao, K V, Location , Email Address kvrao@example.com, Alias kvr")
    assert r["name"] == "Rao, K V" and r["email"] == "kvrao@example.com"           # a comma inside the name stays
    assert parse_ab_row("Name Purchase Team, Title , Location ") is None            # no address: not usable
    assert parse_ab_row("") is None


def ctx_with(book, counts=None, monkeypatch=None):
    app = SimpleNamespace(people=People(DB(Path(tempfile.mkdtemp()) / "t.db")))
    ctx = SimpleNamespace(app=app, scratch={})

    async def fake_book(c, q):
        return book
    monkeypatch.setattr(T, "address_book", fake_book)
    monkeypatch.setattr(T.oc, "interaction_counts", lambda people: counts or {})
    return ctx


def test_one_match_in_the_address_book_is_used(monkeypatch):
    ctx = ctx_with([{"name": "Satish Kumar", "email": "satish@example.com", "title": "Manager", "department": "", "company": ""}], monkeypatch=monkeypatch)
    email, note = asyncio.run(T.resolve_one(ctx, "Satish"))
    assert email == "satish@example.com"
    assert "only match in the Outlook address book" in note


def test_several_matches_are_settled_by_past_mail(monkeypatch):
    book = [{"name": "N Satish", "email": "n.satish@example.com", "title": "", "department": "", "company": ""},
            {"name": "Satish", "email": "satish@example.com", "title": "Manager", "department": "", "company": ""},
            {"name": "Satish B", "email": "satish.b@example.com", "title": "", "department": "", "company": ""}]
    ctx = ctx_with(book, counts={"satish.b@example.com": 30, "satish@example.com": 4}, monkeypatch=monkeypatch)
    email, note = asyncio.run(T.resolve_one(ctx, "Satish"))
    assert email == "satish@example.com"           # the exact name wins over a merely similar one
    assert "Also matched" in note


def test_equally_good_matches_go_to_the_person_you_mail_most(monkeypatch):
    book = [{"name": "Satish Rao", "email": "srao@example.com", "title": "", "department": "", "company": ""},
            {"name": "Satish Babu", "email": "sbabu@example.com", "title": "", "department": "", "company": ""}]
    ctx = ctx_with(book, counts={"sbabu@example.com": 25, "srao@example.com": 2}, monkeypatch=monkeypatch)
    email, note = asyncio.run(T.resolve_one(ctx, "Satish"))
    assert email == "sbabu@example.com"
    assert "interact with most (25 vs 2)" in note


def test_a_short_form_you_confirmed_before_still_wins(monkeypatch):
    ctx = ctx_with([{"name": "Kiran V Reddy", "email": "kiran@example.com", "title": "", "department": "", "company": ""}], monkeypatch=monkeypatch)
    monkeypatch.setattr(T, "backend", lambda app: "graph")
    ctx.app.people.note(name="K V Rao", email="kvrao@example.com", source="mail", sent="mail")
    ctx.app.people.learn("kvr", "mail", ctx.app.people.candidates("K V Rao", "mail")[0]["key"])
    email, _ = asyncio.run(T.resolve_one(ctx, "KVR"))
    assert email == "kvrao@example.com"


def test_no_address_book_falls_back_to_what_was_seen_in_mail(monkeypatch):
    ctx = ctx_with(None, monkeypatch=monkeypatch)
    monkeypatch.setattr(T, "backend", lambda app: "graph")
    ctx.app.people.note(name="Asha Menon", email="asha@example.com", source="mail")
    email, _ = asyncio.run(T.resolve_one(ctx, "Asha"))
    assert email == "asha@example.com"
