"""Safe self-repair of a routine (a schedule).

When a scheduled run did not finish its job, RAM AI can PROPOSE a fix to the routine's written instruction. Nothing changes until
the user has seen exactly what would change, optionally tried it (a test run where every send or change still asks first), and
pressed Apply. Every applied change is kept as an earlier version, so it can be undone with one click.

What a proposal may never do, whatever the model writes: add a recipient, address or chat that the routine did not already name,
drop a 'RUN TOOL' line, or add wording that lifts approval. Such a proposal is thrown away. The model sees only the routine's own
text, which tools ran and how they ended - never mail, chat or file content."""
from __future__ import annotations

import difflib
import json
import re
import time

SCHEMA_NOTE = "tables are created by scheduler.SCHEMA"
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
HANDLE = re.compile(r"@[A-Za-z0-9_]{3,}")
LIFT = re.compile(r"authori[sz]ation granted|without (asking|approval|confirmation)|no approval|skip (the )?approval|auto[- ]?approve|"
                  r"pre-?approved|full access", re.I)

SYSTEM = """You repair the written instruction of a scheduled routine run by a Windows desktop agent. You are given the current \
instruction, how its latest run ended, and which tools ran with their outcomes (names only).

Decide whether the failure can be avoided by changing the instruction text. If yes, return the FULL corrected instruction with the \
smallest change that avoids the failure: another tool or order of steps, an extra check, a retry rule, clearer wording.

Hard rules:
- Keep every 'RUN TOOL' line exactly as it is.
- Do not add any email address, phone number, chat name or recipient that the instruction does not already contain.
- Do not remove or weaken any rule about approval, who may be sent to, or what must not be done. Do not add anything that skips approval.
- Do not add new kinds of actions.
- If the cause is outside the instruction (a page needs the user to sign in, a service is down, an app is missing, the PC was locked, \
a limit was reached), say so and give no instruction.

Reply with JSON only: {"why": "<one or two plain sentences for the user>", "instruction": "<the full corrected instruction, or null>"}"""


def diff_words(old: str, new: str) -> list[dict]:
    """Word-level difference, long unchanged stretches shortened so the change is easy to see."""
    a, b = re.findall(r"\s+|\S+", old or ""), re.findall(r"\s+|\S+", new or "")
    out: list[dict] = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            t = "".join(a[i1:i2])
            out.append({"t": "same", "x": t if len(t) <= 240 else t[:100] + " … " + t[-100:]})
        else:
            if i2 > i1:
                out.append({"t": "del", "x": "".join(a[i1:i2])})
            if j2 > j1:
                out.append({"t": "add", "x": "".join(b[j1:j2])})
    return out


def check_proposal(base: str, new: str) -> str | None:
    """Why this proposed instruction must not be used, or None if it is acceptable."""
    if not 10 <= len(new) <= 4000:
        return "the proposed text has an unusable length"
    if set(EMAIL.findall(new.lower())) - set(EMAIL.findall(base.lower())):
        return "it added an email address the routine did not have"
    if set(HANDLE.findall(new.lower())) - set(HANDLE.findall(base.lower())):
        return "it added a chat or account name the routine did not have"
    keep = [ln.strip() for ln in base.splitlines() if ln.strip().startswith("RUN TOOL")]
    if any(k not in [ln.strip() for ln in new.splitlines()] for k in keep):
        return "it changed a RUN TOOL line"
    if len(LIFT.findall(new)) > len(LIFT.findall(base)):
        return "it added wording that skips approval"
    return None


class Repairs:
    def __init__(self, app):
        self.app = app

    # ---------------- reading
    def _row(self, pid: int) -> dict | None:
        return self.app.db.one("SELECT * FROM schedule_proposals WHERE id=?", (pid,))

    def pending(self, sid: str) -> dict | None:
        r = self.app.db.one("SELECT * FROM schedule_proposals WHERE sid=? AND state IN ('pending','none') ORDER BY id DESC LIMIT 1", (sid,))
        return self.view(r) if r else None

    def view(self, r: dict) -> dict:
        test = None
        if r["test_task"]:
            t = self.app.db.one("SELECT state,result,error FROM tasks WHERE id=?", (r["test_task"],))
            test = {"task_id": r["test_task"], "state": t["state"] if t else "unknown", "detail": ((t or {}).get("result") or (t or {}).get("error") or "")[:300]}
        return {"id": r["id"], "state": r["state"], "why": r["why"], "diff": diff_words(r["base"], r["new"]) if r["new"] else [],
                "new": r["new"], "test": test, "when": time.strftime("%a %d %b, %H:%M", time.localtime(r["ts"]))}

    # ---------------- proposing
    def _evidence(self, s: dict) -> tuple[str, str]:
        tid = s.get("last_task")
        row = self.app.db.one("SELECT state,result,error FROM tasks WHERE id=?", (tid,)) if tid else None
        trace = self.app.lessons.trace(tid) if tid and getattr(self.app, "lessons", None) else []
        outcome = f"{s.get('last_status') or 'unknown'}"
        if row:
            outcome += f"\nFinal state: {row['state']}\nReport: {(row['result'] or row['error'] or '')[:700]}"
        return outcome, "\n".join(trace) or "(no tool steps recorded)"

    async def propose(self, sid: str) -> dict:
        s = self.app.scheduler.get(sid)
        if not s:
            raise ValueError("Unknown schedule")
        if s["running"]:
            raise ValueError("It is running now. Wait for it to finish, then repair it.")
        outcome, trace = self._evidence(s)
        msg = await self.app.deepseek.chat([
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": f"ROUTINE NAME: {s['title']}\n\nCURRENT INSTRUCTION:\n{s['instruction']}\n\nLATEST RUN ENDED AS:\n{outcome}\n\n"
                                        f"TOOL STEPS:\n{trace}"}], temperature=0.1)
        text = (msg.get("content") or "").strip()
        m = re.search(r"\{.*\}", text, re.S)
        try:
            data = json.loads(m.group(0)) if m else {}
        except ValueError:
            data = {}
        why = str(data.get("why") or "").strip()[:600]
        new = data.get("instruction")
        new = new.strip() if isinstance(new, str) else None
        state = "pending"
        if not new or new == s["instruction"].strip():
            state, new = "none", None
            why = why or "RAM AI could not find a change to the instructions that would avoid this."
        else:
            bad = check_proposal(s["instruction"], new)
            if bad:
                state, new = "none", None
                why = f"RAM AI's suggested fix was rejected for safety ({bad}). {why}".strip()
        self.app.db.exec("UPDATE schedule_proposals SET state='superseded' WHERE sid=? AND state IN ('pending','none')", (sid,))
        self.app.db.exec("INSERT INTO schedule_proposals(sid,ts,base,new,why,state,from_task) VALUES(?,?,?,?,?,?,?)",
                         (sid, time.time(), s["instruction"], new, why or "No explanation given.", state, s.get("last_task")))
        pid = self.app.db.one("SELECT MAX(id) m FROM schedule_proposals")["m"]
        self.app.db.audit(s.get("last_task"), self.app.device_name, "repair_proposed", None, {"schedule": sid, "state": state, "why": why[:300]})
        return self.view(self._row(pid))

    # ---------------- acting on a proposal
    def _live(self, sid: str, pid: int) -> dict:
        r = self._row(pid)
        if not r or r["sid"] != sid:
            raise ValueError("That proposal no longer exists")
        if r["state"] != "pending" or not r["new"]:
            raise ValueError("That proposal is not open any more")
        return r

    def test(self, sid: str, pid: int) -> str:
        r = self._live(sid, pid)
        tid = self.app.scheduler.run_now(sid, "test of a proposed fix", instruction=r["new"], test=True)
        self.app.db.exec("UPDATE schedule_proposals SET test_task=? WHERE id=?", (tid, pid))
        return tid

    def apply(self, sid: str, pid: int) -> dict:
        r = self._live(sid, pid)
        cur = self.app.scheduler.get(sid)
        if cur and cur["instruction"] != r["base"]:
            raise ValueError("The routine was changed after this fix was suggested. Ask for a new suggestion.")
        out = self.app.scheduler.update(sid, instruction=r["new"], why="applied a suggested repair")
        self.app.db.exec("UPDATE schedule_proposals SET state='applied' WHERE id=?", (pid,))
        self.app.db.audit(None, self.app.device_name, "repair_applied", None, {"schedule": sid, "proposal": pid})
        return out

    def dismiss(self, sid: str, pid: int) -> None:
        r = self._row(pid)
        if r and r["sid"] == sid:
            self.app.db.exec("UPDATE schedule_proposals SET state='dismissed' WHERE id=? AND state IN ('pending','none')", (pid,))
