"""Searching files: complete, quick, and honest about what it could not reach."""
import os
import time
from types import SimpleNamespace as NS

from ramai.tools import find
from ramai.tools import outlook_com as oc
from ramai.tools.files import SearchArgs, t_search


def ctx_for(*roots):
    from pathlib import Path

    pol = NS(roots=lambda: [{"path": str(r)} for r in roots], resolve=lambda p, **k: Path(p))
    return NS(app=NS(policy=pol), stopped=lambda: False)


def test_nested_folders_are_searched_once_and_network_last():
    got = find.distinct([r"\\srv\share", r"C:\Users\me\Documents", "C:\\Users\\me", "D:\\", r"C:\Users\me2"])
    assert set(got) == {"C:\\Users\\me", "D:\\", r"C:\Users\me2", r"\\srv\share"} and got[-1] == r"\\srv\share"


def test_names_first_then_newest_and_noise_left_out(tmp_path):
    (tmp_path / "process flow").mkdir()
    (tmp_path / "node_modules").mkdir()
    old, new, inside = tmp_path / "Purchase Process Flow.docx", tmp_path / "process flow v2.pdf", tmp_path / "process flow" / "page.txt"
    for f in (old, new, inside, tmp_path / "node_modules" / "process flow.js"):
        f.write_text("x")
    os.utime(old, (1_600_000_000,) * 2)
    r = t_search(SearchArgs(query="process flow"), ctx_for(tmp_path))
    assert [os.path.basename(x["path"]) for x in r["results"]] == [new.name, old.name, "page.txt"]
    assert not r["truncated"]
    r = t_search(SearchArgs(query="process flow", extensions=["pdf"]), ctx_for(tmp_path))
    assert r["count"] == 1
    r = t_search(SearchArgs(query="process", modified_before="2021-01-01"), ctx_for(tmp_path))
    assert [os.path.basename(x["path"]) for x in r["results"]] == [old.name]


def test_a_dead_network_folder_costs_seconds_not_the_search(tmp_path, monkeypatch):
    (tmp_path / "orders.xlsx").write_text("x")
    real = os.scandir

    def scandir(p):
        if str(p).startswith("\\\\"):
            time.sleep(5)
            raise OSError("not reachable")
        return real(p)

    monkeypatch.setattr(find.os, "scandir", scandir)
    t = time.monotonic()
    r = t_search(SearchArgs(query="orders"), ctx_for(tmp_path, r"\\nowhere\share"))
    assert r["count"] == 1 and time.monotonic() - t < 4
    assert r["truncated"] and any("network" in n and "nowhere" in n for n in r["notes"])


def test_a_mail_is_opened_only_once(monkeypatch):
    opened = []

    def window(ol, ns, i, n, view=None):
        opened.append((i, n))
        return {"id": i, "from": "a@b.c", "subject": "s", "body": "word " * 300 if i == "long" else "(empty body)"}

    monkeypatch.setattr(oc, "_read_via_window", window)
    monkeypatch.setattr(oc, "_mail_seen", {})
    a = oc._read_window_once(None, None, "long", 700)
    b = oc._read_window_once(None, None, "long", 900)
    assert len(opened) == 1 and len(a["body"]) == 701 and len(b["body"]) == 901
    oc._read_window_once(None, None, "empty", 700)
    oc._read_window_once(None, None, "empty", 700)
    assert len(opened) == 3                    # an empty read may just have been too early: look again
