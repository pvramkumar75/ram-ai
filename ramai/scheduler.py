"""Scheduled tasks: run an instruction once or on a recurring timetable.

Safety: a schedule carries a *standing approval* the user gave when creating it: the exact recipients it may send to
(email addresses / names / WhatsApp chats). At run time only sends to those recipients are auto-approved; every other
sensitive action still waits for the user. Runs are normal tasks (visible in the timeline and History)."""
from __future__ import annotations

import asyncio
import calendar
import ctypes
import datetime as dt
import json
import re
import time
import uuid

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
PROBLEM = re.compile(r"\b(fail\w*|incomplete|not fully|error|not sent|not done|could not|couldn't|unable|missed|skipped)\b", re.I)
MAX_VERSIONS = 30                    # earlier states kept per schedule
CATCH_UP = dt.timedelta(hours=2)      # run a missed schedule if we are at most this late
LOCKED_RETRY = dt.timedelta(minutes=5)
LOCKED_GIVE_UP = dt.timedelta(hours=2)

SCHEMA = """
CREATE TABLE IF NOT EXISTS schedules(
  id TEXT PRIMARY KEY, title TEXT, instruction TEXT, spec TEXT, allowed TEXT, enabled INTEGER,
  next_run REAL, last_run REAL, last_task TEXT, last_status TEXT, created REAL);
-- every earlier state of a schedule, so any change (by you or by a repair) can be undone
CREATE TABLE IF NOT EXISTS schedule_versions(id INTEGER PRIMARY KEY AUTOINCREMENT, sid TEXT, ts REAL, title TEXT, instruction TEXT,
  spec TEXT, allowed TEXT, why TEXT);
-- fixes RAM AI proposes for a routine that failed; nothing here changes the routine until the user applies it
CREATE TABLE IF NOT EXISTS schedule_proposals(id INTEGER PRIMARY KEY AUTOINCREMENT, sid TEXT, ts REAL, base TEXT, new TEXT, why TEXT,
  state TEXT, test_task TEXT, from_task TEXT);
"""


def _hm(s: str) -> tuple[int, int]:
    h, m = (s or "09:00").strip().split(":")[:2]
    return int(h), int(m)


def next_run(spec: dict, after: dt.datetime) -> dt.datetime | None:
    """Next local time strictly after `after` matching the spec, or None (one-off already past)."""
    kind = spec.get("kind", "once")
    if kind == "once":
        t = dt.datetime.fromisoformat(f"{spec['date']} {spec.get('time', '09:00')}")
        return t if t > after else None
    if kind == "interval":
        mins = max(15, int(spec.get("every_minutes", 60)))
        start = dt.datetime.fromisoformat(spec["start"]) if spec.get("start") else after
        if start > after:
            return start
        n = int((after - start).total_seconds() // (mins * 60)) + 1
        return start + dt.timedelta(minutes=mins * n)
    if kind == "hourly":      # every hour from `time` to `until`, every day: 10:00, 11:00, ... 18:00 - never at night
        h, m = _hm(spec.get("time"))
        last_h, last_m = _hm(spec.get("until") or "18:00")
        first = after.replace(hour=h, minute=m, second=0, microsecond=0)
        for d in range(3):
            start = first + dt.timedelta(days=d)
            end = start.replace(hour=last_h, minute=last_m)
            t = start
            while t <= end:
                if t > after:
                    return t
                t += dt.timedelta(hours=1)
        return None
    h, m = _hm(spec.get("time"))
    day = after.replace(hour=h, minute=m, second=0, microsecond=0)
    for i in range(0, 400):
        cand = day + dt.timedelta(days=i)
        if cand <= after:
            continue
        wd = DAYS[cand.weekday()]
        if kind == "daily":
            return cand
        if kind == "weekdays" and cand.weekday() < 5:
            return cand
        if kind == "weekly" and wd in [d.lower()[:3] for d in spec.get("days", ["mon"])]:
            return cand
        if kind == "monthly":
            dom = int(spec.get("day_of_month", 1))
            last = calendar.monthrange(cand.year, cand.month)[1]
            if cand.day == min(dom, last):
                return cand
    return None


KINDS = ("once", "daily", "weekdays", "weekly", "monthly", "interval", "hourly")


def make_spec(d: dict, old: dict | None = None) -> dict:
    """A timetable from the given fields, checked. `old` keeps an interval's starting point when the interval is unchanged."""
    def clock(v: str) -> tuple[int, int]:
        try:
            h, m = _hm(v)
        except ValueError:
            raise ValueError(f"'{v}' is not a time (use HH:MM)") from None
        if not (0 <= h < 24 and 0 <= m < 60):
            raise ValueError(f"'{v}' is not a time of day")
        return h, m

    kind = d.get("kind") or "daily"
    if kind not in KINDS:
        raise ValueError(f"Unknown repeat '{kind}'")
    spec = {"kind": kind, "time": d.get("time") or "09:00"}
    clock(spec["time"])
    if kind == "once":
        if not d.get("date"):
            raise ValueError("Pick a date")
        spec["date"] = d["date"]
    elif kind == "weekly":
        if not d.get("days"):
            raise ValueError("Pick at least one day")
        spec["days"] = list(d["days"])
    elif kind == "monthly":
        spec["day_of_month"] = min(31, max(1, int(d.get("day_of_month") or 1)))
    elif kind == "hourly":
        spec["until"] = d.get("until") or "18:00"
        if clock(spec["until"]) < clock(spec["time"]):
            raise ValueError("The last time must be after the first time")
    elif kind == "interval":
        every = max(15, int(d.get("every_minutes") or 60))
        spec["every_minutes"] = every
        same = old and old.get("kind") == "interval" and int(old.get("every_minutes", 0)) == every and old.get("start")
        spec["start"] = old["start"] if same else dt.datetime.now().replace(second=0, microsecond=0).isoformat()
    return spec


def describe(spec: dict) -> str:
    k = spec.get("kind")
    t = spec.get("time", "")
    if k == "once":
        return f"once on {spec.get('date')} at {t}"
    if k == "daily":
        return f"every day at {t}"
    if k == "hourly":
        return f"every hour from {t} to {spec.get('until', '18:00')}, every day"
    if k == "weekdays":
        return f"every weekday (Mon-Fri) at {t}"
    if k == "weekly":
        return f"every {', '.join(d.capitalize() for d in spec.get('days', []))} at {t}"
    if k == "monthly":
        return f"monthly on day {spec.get('day_of_month')} at {t}"
    if k == "interval":
        mins = int(spec.get("every_minutes", 60))
        return f"every {mins // 60} h" if mins % 60 == 0 else f"every {mins} min"
    return k or "?"


def session_locked() -> bool:
    """True when the Windows session is locked (apps cannot be driven then)."""
    u = ctypes.windll.user32
    h = u.OpenInputDesktop(0, False, 0x0100)  # DESKTOP_SWITCHDESKTOP
    if not h:
        return True
    try:
        return not u.SwitchDesktop(h)
    finally:
        u.CloseDesktop(h)


class Scheduler:
    def __init__(self, app):
        self.app = app
        self.app.db.conn.executescript(SCHEMA)
        self.app.db.conn.commit()
        self._task: asyncio.Task | None = None
        self._locked_since: dict[str, float] = {}

    # ---------------- CRUD
    def create(self, title: str, instruction: str, spec: dict, allowed: list[str], enabled: bool = True) -> dict:
        nr = next_run(spec, dt.datetime.now())
        if nr is None:
            raise ValueError("That time is already in the past")
        sid = uuid.uuid4().hex[:8]
        self.app.db.exec("INSERT INTO schedules(id,title,instruction,spec,allowed,enabled,next_run,created) VALUES(?,?,?,?,?,?,?,?)",
                         (sid, title[:80], instruction, json.dumps(spec), json.dumps(allowed), 1 if enabled else 0, nr.timestamp(), time.time()))
        self.app.db.audit(None, self.app.device_name, "schedule_created", None, {"id": sid, "title": title, "when": describe(spec), "allowed": allowed})
        return self.get(sid)

    def get(self, sid: str) -> dict | None:
        r = self.app.db.one("SELECT * FROM schedules WHERE id=?", (sid,))
        return self._fmt(r) if r else None

    def list(self) -> list[dict]:
        return [self._fmt(r) for r in self.app.db.query("SELECT * FROM schedules ORDER BY enabled DESC, next_run")]

    def _fmt(self, r: dict) -> dict:
        spec = json.loads(r["spec"])
        return {**r, "spec": spec, "allowed": json.loads(r["allowed"] or "[]"), "when": describe(spec), "running": bool(self.running_tasks(r["id"])),
                "next_run_text": dt.datetime.fromtimestamp(r["next_run"]).strftime("%a %d %b %Y, %H:%M") if r["next_run"] else "—",
                "last_run_text": dt.datetime.fromtimestamp(r["last_run"]).strftime("%a %d %b, %H:%M") if r["last_run"] else "never",
                "versions": self.app.db.one("SELECT COUNT(*) n FROM schedule_versions WHERE sid=?", (r["id"],))["n"],
                "problem": bool(PROBLEM.search(r.get("last_status") or "")),
                "proposal": self.app.repairs.pending(r["id"]) if getattr(self.app, "repairs", None) else None}

    def _remember(self, old: dict, why: str) -> None:
        self.app.db.exec("INSERT INTO schedule_versions(sid,ts,title,instruction,spec,allowed,why) VALUES(?,?,?,?,?,?,?)",
                         (old["id"], time.time(), old["title"], old["instruction"], json.dumps(old["spec"]), json.dumps(old["allowed"]), why))
        self.app.db.exec("DELETE FROM schedule_versions WHERE sid=? AND id NOT IN (SELECT id FROM schedule_versions WHERE sid=? ORDER BY id DESC LIMIT ?)",
                         (old["id"], old["id"], MAX_VERSIONS))

    def versions(self, sid: str) -> list[dict]:
        """Earlier states, newest first, each with what differs from the state that replaced it."""
        cur = self.get(sid)
        out = []
        for r in self.app.db.query("SELECT * FROM schedule_versions WHERE sid=? ORDER BY id DESC", (sid,)):
            v = {"id": r["id"], "title": r["title"], "instruction": r["instruction"], "spec": json.loads(r["spec"]),
                 "allowed": json.loads(r["allowed"] or "[]"), "why": r["why"], "when_text": describe(json.loads(r["spec"])),
                 "saved": dt.datetime.fromtimestamp(r["ts"]).strftime("%a %d %b, %H:%M")}
            if cur:
                v["differs"] = [k for k, a, b in (("name", v["title"], cur["title"]), ("timing", v["spec"], cur["spec"]),
                                                 ("instruction", v["instruction"], cur["instruction"]), ("recipients", v["allowed"], cur["allowed"])) if a != b]
            out.append(v)
        return out

    def restore(self, sid: str, vid: int) -> dict:
        """Put an earlier state back. The state being replaced is kept too, so this can itself be undone."""
        r = self.app.db.one("SELECT * FROM schedule_versions WHERE id=? AND sid=?", (vid, sid))
        if not r:
            raise ValueError("That earlier version no longer exists")
        return self.update(sid, r["title"], r["instruction"], json.loads(r["spec"]), json.loads(r["allowed"] or "[]"), why="restored an earlier version")

    def update(self, sid: str, title: str | None = None, instruction: str | None = None, spec: dict | None = None,
               allowed: list[str] | None = None, why: str = "edited") -> dict:
        """Change a schedule in place (never delete and re-create: that can lose it). What it was is kept in the history."""
        old = self.get(sid)
        if not old:
            raise ValueError("Unknown schedule")
        new_title = (title or old["title"]).strip()[:80]
        new_instruction = instruction or old["instruction"]
        new_spec = spec or old["spec"]
        new_allowed = old["allowed"] if allowed is None else allowed
        nr = old["next_run"]
        if new_spec != old["spec"] or not nr:
            n = next_run(new_spec, dt.datetime.now())
            if n is None:
                raise ValueError("That time is already in the past")
            nr = n.timestamp()
        if (new_title, new_instruction, new_spec, new_allowed) != (old["title"], old["instruction"], old["spec"], old["allowed"]):
            self._remember(old, why)
        self.app.db.exec("UPDATE schedules SET title=?, instruction=?, spec=?, allowed=?, next_run=? WHERE id=?",
                         (new_title, new_instruction, json.dumps(new_spec), json.dumps(new_allowed), nr, sid))
        self.app.db.audit(None, self.app.device_name, "schedule_changed", None, {
            "id": sid, "before": {"title": old["title"], "spec": old["spec"], "allowed": old["allowed"], "instruction": old["instruction"][:2500]},
            "after": {"title": new_title, "when": describe(new_spec), "allowed": new_allowed}})
        return self.get(sid)

    def running_tasks(self, sid: str) -> list[str]:
        orch = getattr(self.app, "orchestrator", None)
        return [tid for tid, (_t, ctx) in list(orch.running.items()) if ctx.schedule and ctx.schedule.get("id") == sid and not ctx.cancel.is_set()] if orch else []

    def cancel_run(self, sid: str) -> int:
        """Stop the run of this schedule that is working now. The schedule itself stays."""
        n = sum(1 for tid in self.running_tasks(sid) if self.app.orchestrator.cancel(tid))
        if n:
            self.app.db.exec("UPDATE schedules SET last_status=? WHERE id=?", ("cancelled by you", sid))
        return n

    def set_enabled(self, sid: str, on: bool) -> None:
        r = self.app.db.one("SELECT spec FROM schedules WHERE id=?", (sid,))
        if not r:
            raise ValueError("Unknown schedule")
        nr = next_run(json.loads(r["spec"]), dt.datetime.now()) if on else None
        if on and nr is None:
            raise ValueError("That time has passed. Edit the schedule to set a new time, then resume it.")
        self.app.db.exec("UPDATE schedules SET enabled=?, next_run=COALESCE(?, next_run) WHERE id=?", (1 if on else 0, nr.timestamp() if nr else None, sid))

    def delete(self, sid: str) -> None:
        old = self.get(sid) or {}
        if old:
            self._remember(old, "deleted")
        self.app.db.exec("DELETE FROM schedules WHERE id=?", (sid,))
        self.app.db.audit(None, self.app.device_name, "schedule_deleted", None,     # enough to put it back
                          {"id": sid, "title": old.get("title"), "spec": old.get("spec"), "allowed": old.get("allowed"),
                           "instruction": (old.get("instruction") or "")[:2500]})

    # ---------------- running
    def run_now(self, sid: str, reason: str = "manual", instruction: str | None = None, test: bool = False) -> str:
        """test=True: a trial of `instruction` (a proposed fix). Nothing is pre-allowed, so every send or change asks the user first,
        and the schedule's own last-run record is left alone."""
        s = self.get(sid)
        if not s:
            raise ValueError("Unknown schedule")
        if test:
            return self.app.orchestrator.create(
                f"[Test of a proposed fix: {s['title']}]\n{instruction or s['instruction']}", self.app.device_name,
                pre_approve=False, schedule={"id": sid, "allowed": [], "title": s["title"], "test": True})
        tid = self.app.orchestrator.create(
            f"[Scheduled: {s['title']} — {s['when']}]\n{s['instruction']}", self.app.device_name,
            pre_approve=False, schedule={"id": sid, "allowed": s["allowed"], "title": s["title"]})
        self.app.db.exec("UPDATE schedules SET last_run=?, last_task=?, last_status=? WHERE id=?", (time.time(), tid, f"started ({reason})", sid))
        return tid

    def finish(self, sid: str, state: str, detail: str = "") -> None:
        """Record how the run ENDED, so the Schedules list shows the outcome instead of a permanent 'started'."""
        if not sid:
            return
        txt = (state or "").strip() or "finished"
        if detail:
            txt = f"{txt}: {detail}"[:200]
        try:
            self.app.db.exec("UPDATE schedules SET last_status=? WHERE id=?", (txt, sid))
        except Exception:
            pass

    def _advance(self, s: dict, now: dt.datetime) -> None:
        nr = next_run(s["spec"], now)
        if nr is None:  # one-off finished
            self.app.db.exec("UPDATE schedules SET enabled=0, next_run=NULL WHERE id=?", (s["id"],))
        else:
            self.app.db.exec("UPDATE schedules SET next_run=? WHERE id=?", (nr.timestamp(), s["id"]))

    def tick(self) -> None:
        now = dt.datetime.now()
        for s in self.list():
            if not s["enabled"] or not s["next_run"] or s["next_run"] > now.timestamp():
                continue
            due = dt.datetime.fromtimestamp(s["next_run"])
            if now - due > CATCH_UP:  # PC was off / RAM AI not running for too long: skip this occurrence
                self.app.db.exec("UPDATE schedules SET last_status=? WHERE id=?", (f"missed {due:%d %b %H:%M} (RAM AI was not running)", s["id"]))
                self.app.db.audit(None, self.app.device_name, "schedule_missed", None, {"id": s["id"], "due": due.isoformat()})
                self._advance(s, now)
                continue
            if session_locked():  # apps cannot be driven on a locked screen: wait and retry
                first = self._locked_since.setdefault(s["id"], time.time())
                if time.time() - first > LOCKED_GIVE_UP.total_seconds():
                    self.app.db.exec("UPDATE schedules SET last_status=? WHERE id=?", ("skipped: PC stayed locked", s["id"]))
                    self._locked_since.pop(s["id"], None)
                    self._advance(s, now)
                else:
                    self.app.db.exec("UPDATE schedules SET last_status=? WHERE id=?", ("waiting: PC is locked, will retry", s["id"]))
                continue
            self._locked_since.pop(s["id"], None)
            self._advance(s, now)
            try:
                self.run_now(s["id"], "on schedule")
            except Exception as e:
                self.app.db.exec("UPDATE schedules SET last_status=? WHERE id=?", (f"error: {e}"[:200], s["id"]))

    async def loop(self) -> None:
        while True:
            try:
                self.tick()
            except Exception:
                pass
            await asyncio.sleep(20)

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.get_running_loop().create_task(self.loop())
