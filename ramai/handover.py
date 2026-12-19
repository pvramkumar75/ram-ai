"""Opening RAM AI when an older copy of the same program is still running.

A second start normally just opens the running copy's window. But when the program files changed since that copy started
(an update, a git pull), it would keep showing the old version. So the second start tells the running copy which code is
on disk now; if that differs and nothing is being worked on, the running copy closes and the new start takes its place.

The running copy decides, because only it knows whether it is busy. It never closes while a task runs, while a taught
task is being recorded or waits to be saved, or for a RAM AI installed in another folder."""
from __future__ import annotations

import hashlib
import os
import time
from pathlib import Path
from typing import Callable

PACKAGE = Path(__file__).resolve().parent


def code_id(package: Path = PACKAGE) -> str:
    """Short fingerprint of the program's .py files (line endings ignored, so git's CRLF changes don't count).
    The window's own files are left out: they are always read fresh from disk."""
    h = hashlib.sha256()
    for f in sorted(package.rglob("*.py"), key=lambda p: p.relative_to(package).as_posix()):
        h.update(f.relative_to(package).as_posix().encode() + b"\0")
        h.update(f.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return h.hexdigest()[:16]


RUNNING = code_id()      # what this process was started with


def _same(a: str, b: str) -> bool:
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def busy(app) -> str:
    """Why this copy must not close now, or "" when it may."""
    if app.orchestrator.running:
        return "a task is running"
    if app.teach.recording or app.teach.review:
        return "a taught task is not saved yet"
    return ""


def decide(app, package: str, code: str, running: str = RUNNING) -> dict:
    """Asked by a second start. {"close": True} means this copy makes way for it."""
    if not code or not _same(package, str(PACKAGE)):
        return {"close": False, "why": "another copy"}
    if code == running:
        app.stale = ""
        return {"close": False, "why": "current"}
    why = busy(app)
    app.stale = why          # shown in the window, so an old version number is explained
    return {"close": not why, "why": why or "older code"}


def exit_now() -> None:
    """Ends this copy at once (every change is already committed to the database)."""
    os._exit(0)


def take_over(base: str, token: str, port_open: Callable[[], bool], wait: float = 12.0) -> bool:
    """Called by a second start. True when the running copy closed and the port is free for this one."""
    import httpx

    try:
        r = httpx.post(base + "/api/handover", json={"package": str(PACKAGE), "code": RUNNING},
                       headers={"X-RAM-Token": token}, timeout=5)
        if r.status_code != 200 or not r.json().get("close"):
            return False
    except Exception:        # an older RAM AI without this call, or no answer: leave it alone
        return False
    end = time.monotonic() + wait
    while time.monotonic() < end:
        if not port_open():
            return True
        time.sleep(0.2)
    return False
