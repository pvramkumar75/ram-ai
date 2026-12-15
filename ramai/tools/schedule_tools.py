"""Agent tools to create, list and delete scheduled tasks."""
from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import Field

from ..policy import PolicyError, Risk
from .base import Args, Registry, Tool


class CreateArgs(Args):
    title: str = Field(max_length=80, description="Short name, e.g. 'Daily price update to my manager'")
    instruction: str = Field(min_length=10, max_length=4000, description="Complete, self-contained instruction to run each time")
    kind: Literal["once", "daily", "weekdays", "weekly", "monthly", "interval", "hourly"]
    until: str | None = Field(None, pattern=r"^\d{1,2}:\d{2}$", description="For kind=hourly: last run of the day, HH:MM ('time' is the first)")
    time: str = Field("09:00", pattern=r"^\d{1,2}:\d{2}$", description="Local time HH:MM (24h)")
    date: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$", description="For kind=once: YYYY-MM-DD")
    days: list[Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]] = Field(default_factory=list, description="For kind=weekly")
    day_of_month: int | None = Field(None, ge=1, le=31, description="For kind=monthly")
    every_minutes: int | None = Field(None, ge=15, le=10080, description="For kind=interval (min 15)")
    allowed_recipients: list[str] = Field(default_factory=list, max_length=20,
                                          description="Emails / WhatsApp chat names this schedule may send to WITHOUT asking each time")


class IdArgs(Args):
    id: str = Field(max_length=20)


class NoArgs(Args):
    pass


class UpdateArgs(Args):
    id: str = Field(max_length=20)
    title: str | None = Field(None, max_length=80)
    instruction: str | None = Field(None, min_length=10, max_length=4000, description="The complete new instruction (only if it changes)")
    kind: Literal["once", "daily", "weekdays", "weekly", "monthly", "interval", "hourly"] | None = None
    time: str | None = Field(None, pattern=r"^\d{1,2}:\d{2}$")
    until: str | None = Field(None, pattern=r"^\d{1,2}:\d{2}$")
    date: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    days: list[Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]] | None = None
    day_of_month: int | None = Field(None, ge=1, le=31)
    every_minutes: int | None = Field(None, ge=15, le=10080)
    allowed_recipients: list[str] | None = Field(None, max_length=20, description="Only if who it may send to changes")


class PauseArgs(Args):
    id: str = Field(max_length=20)
    paused: bool = Field(description="true = pause, false = resume")


def _existing(ctx, sid: str) -> dict:
    s = ctx.app.scheduler.get(sid)
    if not s:
        raise PolicyError("No schedule with that id (use schedule_list)")
    return s


def _new_spec(a: UpdateArgs, old: dict) -> dict | None:
    """The changed timetable, or None when no timing field was given."""
    from ..scheduler import make_spec

    given = {k: getattr(a, k) for k in ("kind", "time", "until", "date", "days", "day_of_month", "every_minutes") if getattr(a, k) is not None}
    if not given:
        return None
    try:
        return make_spec({**old, **given}, old)
    except ValueError as e:
        raise PolicyError(str(e)) from None


async def update_preview(a: UpdateArgs, ctx):
    from ..scheduler import describe

    s = _existing(ctx, a.id)
    spec = _new_spec(a, s["spec"])
    lines = [f"CHANGE SCHEDULE: {s['title']}"]
    if a.title and a.title != s["title"]:
        lines.append(f"New name: {a.title}")
    if spec and spec != s["spec"]:
        lines.append(f"When: {describe(s['spec'])}  ->  {describe(spec)}")
    if a.allowed_recipients is not None and a.allowed_recipients != s["allowed"]:
        lines.append(f"May send WITHOUT asking to: {', '.join(s['allowed']) or 'nobody'}  ->  {', '.join(a.allowed_recipients) or 'nobody'}")
    if a.instruction and a.instruction != s["instruction"]:
        lines.append(f"--- new instruction ---\n{a.instruction[:1800]}\n--- instruction now ---\n{s['instruction'][:900]}")
    if len(lines) == 1:
        raise PolicyError("Nothing to change")
    return {"text": "\n".join(lines), "digest": None}


def t_update(a: UpdateArgs, ctx):
    s = _existing(ctx, a.id)
    try:
        n = ctx.app.scheduler.update(a.id, a.title, a.instruction, _new_spec(a, s["spec"]), a.allowed_recipients)
    except ValueError as e:
        raise PolicyError(str(e)) from None
    return {"changed": n["id"], "title": n["title"], "when": n["when"], "next_run": n["next_run_text"], "enabled": bool(n["enabled"])}


async def pause_preview(a: PauseArgs, ctx):
    s = _existing(ctx, a.id)
    return {"text": f"{'PAUSE' if a.paused else 'RESUME'} SCHEDULE: {s['title']}\nWhen: {s['when']}\n"
                    + ("It will not run until resumed." if a.paused else
                       f"It will run again and may send without asking to: {', '.join(s['allowed']) or 'nobody'}"), "digest": None}


def t_pause(a: PauseArgs, ctx):
    _existing(ctx, a.id)
    try:
        ctx.app.scheduler.set_enabled(a.id, not a.paused)
    except ValueError as e:
        raise PolicyError(str(e)) from None
    s = ctx.app.scheduler.get(a.id)
    return {"id": a.id, "paused": not s["enabled"], "next_run": s["next_run_text"] if s["enabled"] else None}


def t_cancel_run(a: IdArgs, ctx):
    _existing(ctx, a.id)
    return {"cancelled_runs": ctx.app.scheduler.cancel_run(a.id)}


def _spec(a: CreateArgs) -> dict:
    spec = {"kind": a.kind, "time": a.time}
    if a.kind == "once":
        if not a.date:
            raise PolicyError("kind=once needs a date (YYYY-MM-DD)")
        spec["date"] = a.date
    if a.kind == "weekly":
        if not a.days:
            raise PolicyError("kind=weekly needs days, e.g. ['mon']")
        spec["days"] = a.days
    if a.kind == "monthly":
        spec["day_of_month"] = a.day_of_month or 1
    if a.kind == "hourly":
        spec["until"] = a.until or "18:00"
    if a.kind == "interval":
        spec["every_minutes"] = a.every_minutes or 60
        spec["start"] = dt.datetime.now().replace(second=0, microsecond=0).isoformat()
    return spec


def _preview(a: CreateArgs, ctx):
    async def _():
        from ..scheduler import describe, next_run

        spec = _spec(a)
        nr = next_run(spec, dt.datetime.now())
        if nr is None:
            raise PolicyError("That date/time is already in the past")
        rc = ", ".join(a.allowed_recipients) or "nobody (any send will ask you first)"
        text = (f"CREATE SCHEDULE: {a.title}\nWhen: {describe(spec)}  (first run {nr:%a %d %b %Y, %H:%M})\n"
                f"May send WITHOUT asking to: {rc}\n--- instruction it will run ---\n{a.instruction}")
        return {"text": text, "digest": None}

    return _()


def t_create(a: CreateArgs, ctx):
    s = ctx.app.scheduler.create(a.title, a.instruction, _spec(a), a.allowed_recipients)
    return {"created": s["id"], "title": s["title"], "when": s["when"], "next_run": s["next_run_text"], "allowed_recipients": s["allowed"],
            "note": "RAM AI must be running (and the PC unlocked) at that time. Settings → 'Start RAM AI with Windows' helps."}


def t_list(a, ctx):
    return {"schedules": [{k: s[k] for k in ("id", "title", "when", "next_run_text", "last_run_text", "last_status", "enabled", "allowed")}
                          | {"instruction": s["instruction"][:300]} for s in ctx.app.scheduler.list()]}


async def delete_preview(a: IdArgs, ctx):
    s = ctx.app.scheduler.get(a.id)
    if not s:
        raise PolicyError("No schedule with that id (use schedule_list)")
    return {"text": f"DELETE SCHEDULE: {s['title']}\nWhen: {s['when']}\n--- instruction it runs ---\n{s['instruction'][:900]}", "digest": None}


def t_delete(a: IdArgs, ctx):
    if not ctx.app.scheduler.get(a.id):
        raise PolicyError("No schedule with that id (use schedule_list)")
    ctx.app.scheduler.delete(a.id)
    return {"deleted": a.id}


def register(reg: Registry) -> None:
    reg.register(Tool("schedule_create", "Schedule a task to run later or repeatedly (once/daily/weekdays/weekly/monthly/interval/hourly). "
                      "'Every hour between 10 and 18' = kind=hourly, time=10:00, until=18:00 (never interval plus a time check). "
                      "A job that is one tool call must be written as a single line 'RUN TOOL <tool> {json arguments}': it then runs "
                      "without the AI. When changing a schedule keep that line and change only its arguments; create the new one first. "
                      "The user approves it once, including who it may send to.",
                      CreateArgs, t_create, Risk.HIGH, 20, preview=_preview, reversible=True))
    reg.register(Tool("schedule_update", "Change an existing schedule (name, instruction, timing, recipients). Use this to modify - never delete and create again. "
                      "Give only the fields that change. Keep any 'RUN TOOL' line and change only its arguments. Always asks the user.",
                      UpdateArgs, t_update, Risk.HIGH, 20, preview=update_preview))
    reg.register(Tool("schedule_pause", "Pause or resume a schedule without deleting it.", PauseArgs, t_pause, Risk.HIGH, 10, preview=pause_preview))
    reg.register(Tool("schedule_cancel_run", "Stop the run of a schedule that is working right now (the schedule itself stays).", IdArgs, t_cancel_run, Risk.LOW, 10))
    reg.register(Tool("schedule_list", "List scheduled tasks with next run time and last result.", NoArgs, t_list, Risk.READ, 10))
    reg.register(Tool("schedule_delete", "Delete a scheduled task by id. Always asks the user. Delete only what the user asked to remove.",
                      IdArgs, t_delete, Risk.HIGH, 10, preview=delete_preview, reversible=False))
