"""Starting RAM AI again when an older copy runs: it restarts on the new code, but never while it is busy."""
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from ramai import handover as H

ROOT = Path(__file__).resolve().parents[1]
HERE = str(H.PACKAGE)


def test_code_id_follows_the_code_not_line_endings(tmp_path):
    p = tmp_path / "pkg"
    (p / "tools").mkdir(parents=True)
    (p / "a.py").write_bytes(b"x = 1\n")
    (p / "tools" / "b.py").write_bytes(b"y = 1\n")
    first = H.code_id(p)
    (p / "a.py").write_bytes(b"x = 1\r\n")
    (p / "page.js").write_text("ui")
    assert H.code_id(p) == first
    (p / "tools" / "b.py").write_bytes(b"y = 2\n")
    assert H.code_id(p) != first


def test_same_code_stays(app):
    assert H.decide(app, HERE, H.RUNNING)["close"] is False and app.stale == ""


def test_changed_code_closes_when_idle(app):
    assert H.decide(app, HERE.upper() if os.name == "nt" else HERE, "different")["close"] is True


def test_another_installation_is_left_alone(app, tmp_path):
    assert H.decide(app, str(tmp_path), "different") == {"close": False, "why": "another copy"}
    assert H.decide(app, HERE, "")["close"] is False


def test_never_closes_while_busy(app):
    app.orchestrator.running["t"] = (None, None)
    assert H.decide(app, HERE, "different") == {"close": False, "why": "a task is running"}
    assert app.stale == "a task is running"
    app.orchestrator.running.clear()
    app.teach.recording = True
    assert H.decide(app, HERE, "different")["close"] is False
    app.teach.recording = False
    assert H.decide(app, HERE, "different")["close"] is True and app.stale == ""


@pytest.mark.parametrize("late_task", [False, True])
def test_endpoint_closes_unless_a_task_just_started(app, monkeypatch, late_task):
    from fastapi.testclient import TestClient

    from ramai.server import create_api

    left = []
    monkeypatch.setattr(H, "exit_now", lambda: left.append(1))
    body = {"package": HERE, "code": "different"}
    with TestClient(create_api(app, "T", 8765), base_url="http://127.0.0.1:8765") as c:
        assert c.post("/api/handover", json=body).status_code == 401 and not left
        assert c.post("/api/handover", json=body, headers={"X-RAM-Token": "T"}).json()["close"] is True
        if late_task:
            app.orchestrator.running["t"] = (None, None)
        time.sleep(0.8)
        assert left == ([] if late_task else [1])
        assert c.get("/api/status", headers={"X-RAM-Token": "T"}).json()["code"] == H.RUNNING
        app.orchestrator.running.clear()


def test_older_ram_ai_without_the_call_is_left_alone(monkeypatch):
    monkeypatch.setattr(httpx, "post", lambda *a, **k: httpx.Response(404))
    assert H.take_over("http://x", "t", lambda: True) is False


def test_waits_until_the_port_is_free(monkeypatch):
    monkeypatch.setattr(httpx, "post", lambda *a, **k: httpx.Response(200, json={"close": True}))
    answers = iter([True, True, False])
    assert H.take_over("http://x", "t", lambda: next(answers)) is True
    assert H.take_over("http://x", "t", lambda: True, wait=0.5) is False
