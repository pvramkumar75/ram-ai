"""Send the model only the tools a task needs.

Every step used to carry all ~74 tool definitions (about 12,000 tokens) before the task even started. Tools are now sorted into
groups; the group(s) a request needs are picked from its wording, plus a small always-on core. If the wording does not point at
anything, ALL tools are sent exactly as before. The model can ask for more at any time with `need_tools`, so a wrong guess costs
one step, never a failed task.

This only changes what the model is TOLD about. What a tool may do (approval, folders, recipients) is enforced by the executor
and is unchanged. Setting: tool_routing (default on)."""
from __future__ import annotations

import re
from typing import Literal

from pydantic import Field

from .policy import Risk
from .tools.base import Args, Tool

# always sent: planning, asking, memory, looking at the screen (never acting on it), small calculators, skills lookup
CORE = {"set_plan", "ask_user", "need_tools", "remember", "recall", "forget", "list_approved_folders", "calculate", "weighted_average",
        "list_skills", "load_skill", "earlier_task", "screenshot", "describe_screen", "screen_info", "list_windows", "wait"}

GROUPS: dict[str, tuple[str, set[str]]] = {
    "mail": ("Outlook: list, search, read, download attachments, draft and send email",
             {"send_email", "outlook_list_messages", "outlook_read_many", "outlook_find_person", "outlook_search", "outlook_read",
              "outlook_download_attachment", "outlook_create_draft", "send_email_draft"}),
    "whatsapp": ("WhatsApp: find a chat, read, prepare and send messages",
                 {"whatsapp_send_message", "whatsapp_send_extract", "whatsapp_open", "whatsapp_find_chat", "whatsapp_read_chat",
                  "whatsapp_prepare_message", "whatsapp_send_prepared"}),
    "files": ("Files, folders, Excel / Word / PowerPoint documents: list, search, read, write, copy, move, delete",
              {"list_folder", "create_folder", "move_files", "search_files", "read_file", "read_sheet", "write_text_file", "create_workbook",
               "copy_file", "move_file", "delete_file", "create_document", "edit_workbook"}),
    "screen": ("Using other apps: launch, focus, click, type, keyboard, scroll, read text on screen, open links",
               {"launch_app", "focus_window", "ui_elements", "ui_click", "ui_type", "read_screen_text", "click_text", "copy_window_text",
                "mouse_move", "click", "type_text", "hotkey", "scroll", "scroll_to_text", "open_url"}),
    "web": ("Web: search, read a page, ask an online AI", {"web_search", "web_fetch", "ask_chatgpt"}),
    "code": ("Python scripts for data, charts and documents; PowerShell commands; installing packages",
             {"run_command", "run_python", "install_package"}),
    "schedule": ("Schedules: create, list, change, pause, cancel or delete repeating tasks",
                 {"schedule_create", "schedule_update", "schedule_pause", "schedule_cancel_run", "schedule_list", "schedule_delete"}),
    "skills": ("Save a reusable skill / playbook", {"save_skill"}),
    "devices": ("Other computers paired with this one: list them, send files across", {"list_devices", "transfer_file"}),
}

TRIGGERS: dict[str, re.Pattern] = {k: re.compile(v, re.I) for k, v in {
    "mail": r"\b(e-?mails?|mails?|outlook|inbox|sent items|drafts?|attachments?|unread|repl(y|ies)|cc|bcc|forward|subject|sender|approval request)\b",
    "whatsapp": r"\b(whats ?app|wa message|wa chat)\b",
    "files": r"\b(files?|folders?|directory|excel|workbooks?|spreadsheets?|sheets?|xlsx?|csv|word|docx?|pdf|pptx?|powerpoint|presentations?|"
             r"documents?|reports?|desktop|downloads?|attachments?|save|copy|move|rename|delete|invoices?|quotations?|purchase orders?|po)\b",
    "screen": r"\b(screens?|click|windows?|app|apps|application|sap|tally|browser|chrome|edge|portal|log ?in|sign in|notepad|screenshot|mouse|"
              r"keyboard|task manager|minimi[sz]e|scroll|button|menu|dialog|type into|taskbar)\b",
    "web": r"\b(web|search|google|online|internet|website|news|latest|current|prices?|rates?|lme|mcx|stock|weather|https?|www|url|link|chatgpt|gemini)\b",
    "code": r"\b(python|script|powershell|command|cmd|pandas|analy[sz]e|analysis|charts?|graphs?|plot|pivot|forecast|regression|statistics|"
            r"automate|install|package|pip|winget|reconcil\w*|compare|compute)\b",
    "schedule": r"\b(schedules?|scheduled|every (day|hour|week|month|morning|evening|mon|tue|wed|thu|fri|sat|sun)\w*|daily|hourly|weekly|"
                r"monthly|recurring|remind\w*|routine|automation)\b",
    "skills": r"\b(skills?|playbook|teach|learn)\b",
    "devices": r"\b(devices?|other (pc|computer)s?|another (pc|computer)|remote|transfer|office pc|home pc|laptop)\b",
}.items()}

# a request about X usually needs Y as well (saving a mail attachment, building a report from data...)
ALSO = {"code": {"files"}}


def group_of(name: str) -> str | None:
    for g, (_d, names) in GROUPS.items():
        if name in names:
            return g
    return None


def unassigned(registry) -> list[str]:
    """Tools in neither the core nor a group. They are sent always (safe), but a test insists new tools are placed on purpose."""
    return [n for n in registry.names() if n not in CORE and group_of(n) is None]


def select(instruction: str) -> set[str] | None:
    """The groups this request needs, or None = send everything (the wording did not point anywhere)."""
    hit = {g for g, rx in TRIGGERS.items() if rx.search(instruction or "")}
    if not hit:
        return None
    for g in list(hit):
        hit |= ALSO.get(g, set())
    return hit


def include(groups: set[str] | None):
    """A filter for Registry.specs: core + the chosen groups (unassigned tools always included)."""
    if groups is None:
        return None
    return lambda name: name in CORE or group_of(name) is None or group_of(name) in groups


class NeedArgs(Args):
    groups: list[Literal["mail", "whatsapp", "files", "screen", "web", "code", "schedule", "skills", "devices"]] = Field(
        min_length=1, max_length=8, description="Which tool groups to switch on: " + "; ".join(f"{g} = {d}" for g, (d, _n) in GROUPS.items()))


def t_need(a: NeedArgs, ctx):
    have = ctx.scratch.get("tool_groups")
    if have is None:
        return {"note": "All tools are already available."}
    new = [g for g in a.groups if g not in have]
    have.update(new)
    return {"added": new or "none (already on)", "note": "The new tools appear in your tool list from your next step. Call them then."}


def register(reg) -> None:
    reg.register(Tool("need_tools", "Switch on more tools when the ones you have cannot do what the task needs (for example: you have only mail "
                      "tools but must also use another app on screen). Costs nothing.", NeedArgs, t_need, Risk.READ, 5))


def summary(registry, groups: set[str] | None, app=None) -> dict:
    """For the history: how many tools, and roughly how much smaller the request is."""
    import json

    allt = registry.specs(app)
    sel = registry.specs(app, include(groups))
    full, part = len(json.dumps(allt)), len(json.dumps(sel))
    return {"groups": sorted(groups) if groups is not None else "all", "tools": f"{len(sel)} of {len(allt)}",
            "tokens_sent_per_step": part // 4, "tokens_saved_per_step": (full - part) // 4}
