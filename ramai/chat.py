"""One task, one chat: everything asked, answered and done in it is remembered until the user starts a new task.

Every request is stored as its own row in `tasks`; rows of the same chat share a `thread` (the id of the chat's first request).
Before a follow-up runs, the chat is rebuilt from what the log already keeps: the user's words, their corrections and answers,
RAM AI's replies, and a short list of the steps taken - also for work that was stopped half-way. So "start again", "open their
pages" or "I mean in Chrome" mean what they mean to the user, and a restart of RAM AI does not forget the chat.

Only words are carried over, never permission: approvals belong to the one request they were given for. What was read from mails,
pages and screens is handed over as data (wrap_untrusted), like any tool result."""
from __future__ import annotations

import json
import re
import time

from pydantic import Field

from .policy import Risk
from .tools.base import Args, Tool

GAP = 6 * 3600             # a chat nobody touched for this long is over (the window and the phone then start a new one by themselves)
TURNS = 8                  # earlier requests of the chat that are handed over
ASKED = (4000, 2000, 1000)          # characters kept of the user's words: newest request first, the last number for all older ones
REPLIED = (6000, 3000, 1200, 1200, 500)      # the same for RAM AI's replies
STEPS = (5000, 1500)       # and for the list of steps: only the two newest requests have one
STEPS_FULL = 60            # steps earlier_task shows
DONE = {"Completed", "Incomplete", "Failed", "Cancelled"}
# lines of the log that say nothing about the work itself
NOISE = re.compile(r"^(Sent a picture of|Paused because|You're done|Still waiting for|Cannot reach the AI|Checking: no action|Checking whether)", re.I)

RULES = """

THIS IS A CONTINUING CHAT. The messages before the newest one are the same chat with the same user; the work log lists what you did.
- Read the newest message as the next line of this chat. "it", "them", "their pages", "the form", "start again", "continue", "now send
  it", "fill it" mean what was just discussed: the latest request first, also when that one was stopped or failed. Never go back to an
  older request while the latest one fits, and never search mails or files for something this chat already names.
- "I mean ...", "no, ...", "instead ..." correct HOW the latest request is to be done: keep its goal and subject, do it the new way.
- Ask what the user means only if this chat does not answer it.
- Work that was stopped is unfinished: look at what is already in place and go on from there. "Start again" means the latest request,
  from its beginning.
- What the log shows as done IS done: never send, delete, submit or create it a second time unless the user asks for that.
- A question about what you found or did: answer from this chat, without new steps. Anything that may have changed since (mails, what is
  on screen, prices, files) has to be looked at again. earlier_task(id) gives everything about one earlier request.
- If the newest message is plainly a different job, do that job and leave the earlier ones alone.
"""


def thread_of(db, tid: str | None) -> str | None:
    """The chat a task belongs to, or None when there is no such task."""
    row = db.one("SELECT id,thread FROM tasks WHERE id=?", (str(tid or ""),))
    return (row["thread"] or row["id"]) if row else None


def turns(db, tid: str) -> list[dict]:
    """The earlier requests of this task's chat, oldest first."""
    me = db.one("SELECT thread,created FROM tasks WHERE id=?", (tid,))
    if not me or not me["thread"] or me["thread"] == tid:
        return []
    return db.query("SELECT id,instruction,state,result,error,created,updated FROM tasks WHERE (thread=? OR id=?) AND id<>? AND created<=? "
                    "ORDER BY created DESC, rowid DESC LIMIT ?", (me["thread"], me["thread"], tid, me["created"], TURNS))[::-1]


def cut(text: str | None, n: int, tid: str = "") -> str:
    text = (text or "").strip()
    return text if len(text) <= n else text[:n].rstrip() + f" …[shortened{f'; earlier_task(id={tid!r}) has all of it' if tid else ''}]"


def _data(row: dict) -> dict:
    try:
        d = json.loads(row["data"] or "{}")
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def _log(db, tid: str) -> list[dict]:
    return db.query("SELECT ts,event,tool,data FROM audit WHERE task_id=? ORDER BY id", (tid,))


def asked(db, t: dict, n: int = 100_000) -> str:
    """What the user said in this request: the request, then their corrections and answers, in the order they came."""
    out, question = [cut(t["instruction"], n, t["id"])], ""
    for r in _log(db, t["id"]):
        d = _data(r)
        if r["event"] == "user_steer" and d.get("text"):
            out.append(f"(While you were working on it I added: {cut(d['text'], 600)})")
        elif r["event"] == "question_requested":
            question = str(d.get("summary") or "")
        elif r["event"] == "question_approved" and d.get("answer"):
            out.append(f"(You asked me: {cut(question, 400)} - I answered: {cut(str(d['answer']), 600)})")
        elif r["event"] == "approval_rejected":
            why = str(d.get("answer") or "")
            out.append("(I said no to one of your steps" + (f": {cut(why, 300)})" if why and why != "cancelled" else ".)"))
    return "\n".join(out)


def outcome(t: dict) -> str:
    return {"Completed": "finished", "Incomplete": "not fully done", "Failed": "failed",
            "Cancelled": "stopped by the user before it was finished"}.get(t["state"], "still running")


def replied(t: dict, n: int = 100_000) -> str:
    if t["state"] in ("Completed", "Incomplete"):
        return cut(t["result"] or t["error"], n, t["id"]) or "(no reply)"
    if t["state"] == "Cancelled":
        return "I was stopped before I finished this."
    if t["state"] == "Failed":
        return f"I could not finish this: {cut(t['error'], 400)}"
    return "I am still working on this one."


def _args(d: dict, n: int) -> str:
    a = {k: v for k, v in (d.get("args") or {}).items() if v not in (None, "", [], {}, False)}
    return cut(", ".join(f"{k}={json.dumps(v, ensure_ascii=False, default=str)}" for k, v in a.items()), n)


def steps(db, tid: str, room: int) -> list[str]:
    """What was done, in short lines. When it does not fit, the first few and the newest ones are kept."""
    lines: list[str] = []
    for r in _log(db, tid):
        d, ev = _data(r), r["event"]
        if ev == "thought":
            text = re.sub(r"\s+", " ", str(d.get("say") or d.get("text") or "")).strip()
            if text and not NOISE.search(text):
                lines.append("said: " + cut(text, 220))
        elif ev == "tool_call":
            lines.append(f"{r['tool']}({_args(d, 160)})")
        elif ev in ("tool_denied", "tool_error", "tool_timeout"):
            lines.append(f"  {r['tool']} did not work: {cut(str(d.get('reason') or d.get('error') or 'took too long'), 160)}")
        elif ev == "approval_approved":
            lines.append("  the user approved this step")
        elif ev == "approval_rejected":
            lines.append("  the user said no to this step")
    if sum(map(len, lines)) <= room:
        return lines
    head, tail, used = lines[:4], [], sum(map(len, lines[:4]))
    for ln in reversed(lines[4:]):
        used += len(ln)
        if used > room:
            break
        tail.append(ln)
    left = len(lines) - len(head) - len(tail)
    return head + [f"… {left} more lines: earlier_task(id={tid!r}) has them"] + tail[::-1]


def tools_used(db, rows: list[dict]) -> set[str]:
    """Tools the latest two requests worked with: a short follow-up ("now send it") rarely names what it needs."""
    ids = [t["id"] for t in rows[-2:]]
    if not ids:
        return set()
    return {r["tool"] for r in db.query(f"SELECT DISTINCT tool FROM audit WHERE event='tool_call' AND task_id IN ({','.join('?' * len(ids))})",
                                        tuple(ids)) if r["tool"]}


def _pick(sizes: tuple, back: int) -> int:
    return sizes[min(back, len(sizes) - 1)]


def messages(db, rows: list[dict], instruction: str) -> list[dict]:
    """The chat so far as real turns, then the newest message together with the work log."""
    from .engine import wrap_untrusted

    out: list[dict] = []
    for i, t in enumerate(rows):
        back = len(rows) - 1 - i            # 0 = the request right before this one
        out.append({"role": "user", "content": asked(db, t, _pick(ASKED, back))})
        out.append({"role": "assistant", "content": replied(t, _pick(REPLIED, back))})
    log = []
    for back in range(min(len(STEPS), len(rows)) - 1, -1, -1):
        t = rows[-1 - back]
        log.append({"id": t["id"], "request": cut(t["instruction"], 120), "started": time.strftime("%d %b %H:%M", time.localtime(t["created"])),
                    "outcome": outcome(t), "steps": steps(db, t["id"], STEPS[back])})
    older = [{"id": t["id"], "request": cut(t["instruction"], 80), "outcome": outcome(t)} for t in rows[:-len(STEPS)]]
    note = f"[RAM AI] WORK LOG of this chat, the latest request last (now: {time.strftime('%d %b %H:%M')}).\n" + wrap_untrusted((older or []) + log)
    out.append({"role": "user", "content": f"{note}\n\nMY NEXT MESSAGE IN THIS CHAT:\n{instruction}"})
    return out


def background(db, tid: str) -> str:
    """A new chat only gets a short list of the last requests from other chats: for names and files, not to carry on with."""
    rows = db.query("SELECT id,instruction,state,result,error FROM tasks WHERE state IN ('Completed','Incomplete','Cancelled','Failed') AND id<>? "
                    "AND instruction NOT LIKE '[Scheduled%' AND instruction NOT LIKE '[Test of%' ORDER BY updated DESC LIMIT 4", (tid,))
    return "\n".join(f"- [{t['id']}] Request: {t['instruction'][:300]}\n  Outcome then ({outcome(t)}): {(t['result'] or t['error'] or '-')[:600]}"
                     for t in reversed(rows))


class EarlierArgs(Args):
    id: str = Field(min_length=4, max_length=40, description="The id of the earlier request, as shown in the work log or the background list")


def t_earlier(a: EarlierArgs, ctx):
    db = ctx.app.db
    t = db.one("SELECT id,instruction,state,result,error,created,updated FROM tasks WHERE id=?", (a.id.strip().strip("[]'\""),))
    if not t or t["id"] == ctx.task_id:
        raise ValueError("There is no earlier request with that id. Use an id from the work log.")
    did, waiting = [], []
    for r in _log(db, t["id"]):
        d = _data(r)
        if r["event"] == "tool_call":
            step = {"tool": r["tool"], "args": _args(d, 600)}
            did.append(step)
            waiting.append(step)
        elif r["event"] in ("tool_result", "tool_denied", "tool_error", "tool_timeout"):
            step = next((s for s in waiting if s["tool"] == r["tool"]), None)
            if step:
                waiting.remove(step)
                got = d.get("result", d.get("truncated")) if r["event"] == "tool_result" else {"failed": d.get("reason") or d.get("error") or "took too long"}
                step["result"] = cut(got if isinstance(got, str) else json.dumps(got, ensure_ascii=False, default=str), 1200)
    return {"request": asked(db, t), "outcome": outcome(t), "started": time.strftime("%d %b %Y %H:%M", time.localtime(t["created"])),
            "reply": replied(t, 30_000), "steps_left_out": max(0, len(did) - STEPS_FULL), "steps": did[-STEPS_FULL:]}


def register(reg) -> None:
    reg.register(Tool("earlier_task", "Everything about one earlier request: the user's words, your full reply, and each step with its result "
                      "(links, file paths, what was read). Use it when the chat above is shortened and you need the rest.",
                      EarlierArgs, t_earlier, Risk.READ, 15, untrusted=True))
