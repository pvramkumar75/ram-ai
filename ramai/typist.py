"""RAM AI types what it wants to tell you on the screen, over whatever app it is working in (setting type_on_screen).

While a task runs RAM AI's own window is out of sight, so its words would be too. This panel near the bottom of the screen
types them letter by letter: what it is about to do, a question, that it needs your OK, and how it ended. A small line under
it says what it is doing right now. Clicks pass through it, screen captures leave it out (so RAM AI never reads its own words)
and it never makes a step wait: everything here happens on a thread of its own.

It says nothing while RAM AI's own window is in front (the same words are there), and a scheduled job only speaks up when it
needs you."""
from __future__ import annotations

import ctypes
import math
import os
import re
import threading
import time
from ctypes import wintypes
from urllib.parse import urlsplit

from . import uia
from .pointer import draw, overlay, u32

SPEED = 55                # letters per second
IDLE = 25.0               # no news for this long while working: disappear (it comes back with the next step)
LONGEST = 170             # letters of one message; the whole answer is in RAM AI's window
BLUE, INK, GREY = (124, 176, 255), (255, 255, 255), (178, 190, 210)
PAPER, EDGE = (16, 26, 46, 232), (92, 122, 176, 150)

RULES = """

YOUR WORDS ARE TYPED ON THE SCREEN over the app you are working in, because your own window is out of sight:
- When you start something new (not for every small step), put ONE short plain sentence for the user in the text of the same reply
  that calls the tool, e.g. "I'll open Outlook and look at today's mails." or "Two of these need a reply, so I'm opening them."
  Say what you are doing or what you just found, as you would to a colleague. At most 20 words. No tool names, ids or markdown,
  no plans or doubts, and nothing the user would not understand.
- Never spend a reply on that sentence alone: it always goes with the tool call."""


# ------------------------------------------------------------------ what to say
def tidy(text: str, longest: int = LONGEST) -> str:
    """The first sentence or two of a reply, as plain words."""
    lines = [re.sub(r"^\s*(?:[-*#>]+|\d+[.)])\s*", "", x).strip() for x in str(text or "").split("\n")]
    s = next((x for x in lines if re.search(r"\w", x) and not x.startswith("|")), "")
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    s = re.sub(r"\s+", " ", re.sub(r"[*`]|__", "", s)).strip()
    if len(s) <= longest:
        return s
    cut = [m.end() for m in re.finditer(r"[.!?](?=\s)", s) if 25 <= m.end() <= longest]
    return s[:cut[-1]] if cut else s[:longest].rsplit(" ", 1)[0].rstrip(",;:- ") + "…"


def to_you(text: str) -> str:
    """The model's own sentence to the user, or "" when it is not meant for a person (working notes, ids, tool names)."""
    s = tidy(text)
    return "" if s.startswith(("{", "[")) or re.search(r"\b[a-z]+_[a-z_]+\b|[0-9A-Fa-f]{12,}", s) else s


def _short(v, n: int = 44) -> str:
    s = re.sub(r"\s+", " ", str(v or "")).strip()
    return s if len(s) <= n else s[:n - 1].rstrip() + "…"


def _file(p) -> str:
    return _short(os.path.basename(str(p or "").rstrip("\\/")) or p)


def _site(u) -> str:
    u = str(u or "")
    return _short((urlsplit(u if "//" in u else "//" + u).hostname or u).removeprefix("www."))


def _mails(a) -> str:
    n = len(a.get("ids") or [])
    return "Reading the mail" if n <= 1 else f"Reading {n} mails"


STEPS = {
    "outlook_list_messages": lambda a: "Looking at your mails",
    "outlook_search": lambda a: f"Searching your mail for “{_short(a.get('query'))}”",
    "outlook_read_many": _mails, "outlook_read": _mails,
    "outlook_find_person": lambda a: f"Looking up {_short(a.get('name'))}",
    "send_email": lambda a: "Sending the mail", "send_email_draft": lambda a: "Sending the mail",
    "whatsapp_open": lambda a: "Opening WhatsApp",
    "whatsapp_find_chat": lambda a: f"Looking for the chat with {_short(a.get('query'))}",
    "whatsapp_read_chat": lambda a: f"Reading the chat with {_short(a.get('contact'))}",
    "whatsapp_prepare_message": lambda a: f"Writing a message to {_short(a.get('contact'))}",
    "whatsapp_send_message": lambda a: f"Sending the message to {_short(a.get('contact'))}",
    "whatsapp_send_prepared": lambda a: "Sending the message",
    "launch_app": lambda a: f"Opening {_short(a.get('name'))}",
    "open_url": lambda a: f"Opening {_site(a.get('url'))}",
    "focus_window": lambda a: f"Switching to {_short(a.get('title_contains'))}",
    "web_search": lambda a: f"Searching the web for “{_short(a.get('query'))}”",
    "web_fetch": lambda a: f"Reading {_site(a.get('url'))}",
    "click": lambda a: "Clicking", "mouse_move": lambda a: "Pointing",
    "click_text": lambda a: f"Clicking “{_short(a.get('text'))}”",
    "ui_click": lambda a: f"Clicking “{_short(a.get('name'))}”",
    "type_text": lambda a: "Typing", "ui_type": lambda a: "Typing",          # never what is typed: it may be private
    "hotkey": lambda a: "Pressing " + "+".join(str(k).capitalize() for k in (a.get("keys") or [])[:4]),
    "scroll": lambda a: "Scrolling",
    "scroll_to_text": lambda a: f"Looking for “{_short(a.get('text'))}” further down",
    "read_screen_text": lambda a: "Reading the screen", "screenshot": lambda a: "Looking at the screen",
    "describe_screen": lambda a: "Looking at the screen", "ui_elements": lambda a: "Looking at the screen",
    "copy_window_text": lambda a: "Reading the window",
    "wait": lambda a: f"Waiting for “{_short(a.get('until_text'))}”" if a.get("until_text") else "Waiting a moment",
    "read_file": lambda a: f"Reading {_file(a.get('path'))}", "read_sheet": lambda a: f"Reading {_file(a.get('path'))}",
    "list_folder": lambda a: f"Looking in {_file(a.get('path'))}",
    "search_files": lambda a: f"Looking for “{_short(a.get('query'))}” in your files",
    "create_folder": lambda a: f"Making the folder {_file(a.get('path'))}",
    "create_workbook": lambda a: "Making the Excel file", "edit_workbook": lambda a: "Changing the Excel file",
    "create_document": lambda a: "Writing the document", "write_text_file": lambda a: f"Writing {_file(a.get('path'))}",
    "run_python": lambda a: "Calculating", "calculate": lambda a: "Calculating",
    "run_command": lambda a: "Running a command", "ask_chatgpt": lambda a: "Asking ChatGPT",
}


def step(tool: str | None, args: dict | None) -> str:
    """What a tool call does, in a few words; "" for steps that mean nothing to the user."""
    try:
        return STEPS[tool](args or {}) if tool in STEPS else ""
    except Exception:
        return ""


ASKS = {"send_email": "May I send this mail?", "send_email_draft": "May I send this mail?",
        "whatsapp_send_message": "May I send this WhatsApp message?", "whatsapp_send_prepared": "May I send this WhatsApp message?",
        "control_session": "May I use the mouse and keyboard?", "run_command": "May I run a command on this PC?",
        "run_python": "May I run a small program I wrote?", "install_package": "May I install something?",
        "remember": "May I remember this?"}


def about(summary: str) -> str:
    """Who or what an approval is about: the first line that names it."""
    for x in str(summary or "").split("\n"):
        m = re.match(r"\s*(to chat|to|subject|file|path|from|folder|command)\s*:\s*(\S.*)$", x, re.I)
        if m:
            return _short(re.sub(r"\s*\((?:you asked for|picked)\b.*$", "", m.group(2)), 80)
    return ""


def readable(text: str) -> bool:
    """Indian scripts need letter shaping that this drawing cannot do; say nothing rather than show broken letters."""
    return not re.search(r"[\u0900-\u0D7F\u0600-\u06FF]", text or "")


# ------------------------------------------------------------------ the picture
def _fonts(k: float):
    from PIL import ImageFont

    def font(name, size):
        try:
            return ImageFont.truetype(name, round(size * k))
        except OSError:
            return ImageFont.load_default(round(size * k))

    return font("seguisb.ttf", 18), font("segoeui.ttf", 13), font("seguisb.ttf", 11)


def wrap(text: str, font, width: float, lines: int = 4) -> list[str]:
    out, cur = [], ""
    for w in text.split():
        while font.getlength(w) > width and len(w) > 1:       # one endless word, such as a path
            n = max(1, int(len(w) * width / font.getlength(w)) - 1)
            if cur:
                out.append(cur)
                cur = ""
            out.append(w[:n])
            w = w[n:]
        t = f"{cur} {w}".strip()
        if cur and font.getlength(t) > width:
            out.append(cur)
            cur = w
        else:
            cur = t
    out += [cur] if cur else []
    if len(out) > lines:
        out = out[:lines]
        out[-1] = out[-1].rstrip(".,;: ") + "…"
    return out


class Page:
    """One message laid out once; `frame` draws it with the first n letters typed."""

    def __init__(self, main: str, sub: str, k: float = 1.0, widest: int = 720):
        self.k = k
        big, small, tag = self.fonts = _fonts(k)
        inner = min(widest, round(720 * k)) - round(48 * k)
        self.lines = wrap(main, big, inner)
        while sub and small.getlength(sub) > inner:
            sub = sub[:-2].rstrip("… ") + "…"
        self.sub, self.letters = sub, sum(len(x) for x in self.lines)
        wide = max([big.getlength(x) for x in self.lines] + [small.getlength(sub) if sub else 0, 150 * k])
        self.row = round(25 * k)
        self.size = (math.ceil(wide) + round(48 * k), round(36 * k) + self.row * len(self.lines) + (round(23 * k) if sub else round(5 * k)))
        self.paper = None

    def frame(self, n: int, caret: bool = False):
        from PIL import Image, ImageDraw

        k, (w, h), (big, small, tag) = self.k, self.size, self.fonts
        if self.paper is None:                    # drawn double size, then reduced: smooth corners
            p = Image.new("RGBA", (w * 2, h * 2), PAPER[:3] + (0,))
            ImageDraw.Draw(p).rounded_rectangle([1, 1, w * 2 - 2, h * 2 - 2], radius=28 * k, fill=PAPER, outline=EDGE, width=round(2 * k))
            self.paper = p.resize((w, h), Image.LANCZOS)
        im = self.paper.copy()
        text = Image.new("RGBA", (w, h), (255, 255, 255, 0))
        d = ImageDraw.Draw(text)
        x, y = round(22 * k), round(10 * k)
        d.text((x, y), "RAM AI", font=tag, fill=BLUE + (255,))
        y += round(17 * k)
        left = n
        for i, line in enumerate(self.lines):
            part = line[:max(0, left)]
            if part:
                d.text((x, y), part, font=big, fill=INK + (255,))
            if caret and 0 <= left <= len(line) and (left < len(line) or i == len(self.lines) - 1):
                cx = x + big.getlength(part) + 2 * k
                d.rectangle([cx, y + 5 * k, cx + 2 * k, y + 21 * k], fill=BLUE + (255,))
            left -= len(line)
            y += self.row
        if self.sub:
            d.text((x, y + round(2 * k)), self.sub, font=small, fill=GREY + (255,))
        return Image.alpha_composite(im, text)


def place(size, area, avoid, k: float = 1.0) -> tuple[int, int]:
    """Near the bottom of the screen; at the top when RAM AI is working (or its small window is) down there."""
    (w, h), (l, t, r, b) = size, area
    x = l + (r - l - w) // 2
    spots = [(x, b - h - round(56 * k)), (x, t + round(52 * k))]

    def free(p):
        return not any(p[0] < a[2] and a[0] < p[0] + w and p[1] < a[3] and a[1] < p[1] + h for a in avoid)

    return next((p for p in spots if free(p)), spots[0])


# ------------------------------------------------------------------ the panel
class Typist:
    def __init__(self, app=None, enabled: bool = True):
        self.app, self.enabled = app, enabled
        self.thread: threading.Thread | None = None
        self.hwnd, self.visible = 0, False
        self._lock, self._new = threading.Lock(), threading.Event()
        self.main, self.sub, self.until = "", "", 0.0         # until: 0 = nothing to show
        self.asking, self.serial = False, 0                   # asking: stays until you answered

    def on(self) -> bool:
        return self.enabled and (self.app is None or bool(self.app.settings.get("type_on_screen", True)))

    # ------------------------------------------------ what happened -> what to say
    def _scheduled(self, tid) -> bool:
        item = getattr(getattr(self.app, "orchestrator", None), "running", {}).get(tid)
        return bool(item and getattr(item[1], "schedule", None))

    def event(self, tid, event: str, tool=None, data=None) -> None:
        """Every entry of the task log comes past here."""
        if not tid or not self.on():
            return
        d = data if isinstance(data, dict) else {}
        asks = event in ("approval_requested", "question_requested")
        answered = re.match(r"(approval|question)_(approved|rejected)$", event)
        quiet = str(d.get("instruction") or "").startswith("[Scheduled") or self._scheduled(tid)
        if quiet and not asks and not answered:
            return
        if event == "task_created":
            self.say("On it: " + _short(tidy(d.get("instruction")), 90))
        elif event == "thought":
            s = to_you(d["say"]) if "say" in d else ("" if "secs" in d else to_you(d.get("text")))     # secs: the model's own notes
            if s:
                self.say(s)
        elif event == "tool_call":
            s = step(tool, d.get("args"))
            if s:
                self.doing(s)
        elif event in ("tool_error", "tool_timeout"):
            self.doing("That step didn't work")
        elif event == "approval_requested":
            ask, who = ASKS.get(tool, "May I go ahead?"), about(d.get("summary"))
            self.say(f"{ask[:-1]} to {who}?" if who and "send" in ask else f"{ask} {who}".strip(), self._how(d.get("id")), asking=True)
        elif event == "question_requested":
            self.say(tidy(d.get("summary")), "Answer in the small RAM AI window, or say it", asking=True)
        elif answered:
            if d.get("answer") == "cancelled" or quiet:
                self.clear()
            else:
                self.say("Thanks, going ahead." if answered.group(1) == "approval" and answered.group(2) == "approved"
                         else "Thanks." if answered.group(2) == "approved" else "OK, I won't do that.")
        elif event == "user_steer":
            self.say("Got it: " + _short(d.get("text"), 90))
        elif event in ("task_completed", "task_incomplete"):
            self.say(tidy(d.get("result")), ending=True)
        elif event == "task_failed":
            self.say("I couldn't finish this. " + tidy(d.get("error"), 120), ending=True)
        elif event == "task_cancelled":
            self.say("Stopped.", ending=True)

    def _how(self, aid) -> str:
        try:
            row = self.app.db.one("SELECT * FROM approvals WHERE id=?", (aid,))
            if row and self.app.approvals.voice_allowed(row) and self.app.wake.hands_free and not self.app.mic_off():
                return "Say “confirm” or “no”, or use the buttons in the small RAM AI window"
        except Exception:
            pass
        return "Choose in the small RAM AI window"

    def say(self, text: str, sub: str = "", asking: bool = False, ending: bool = False) -> None:
        """Type a new message."""
        if not text or not readable(text) or not self.on():
            return
        stay = 660.0 if asking else min(20.0, 7 + len(text) / 14) if ending else IDLE
        with self._lock:
            self.main, self.sub, self.asking = text, sub if readable(sub) else "", asking
            self.until, self.serial = time.monotonic() + stay, self.serial + 1
        self._wake()

    def doing(self, text: str) -> None:
        """The small line: what is going on right now, under the message that is there."""
        if not text or not readable(text) or not self.on():
            return
        with self._lock:
            if self.asking or time.monotonic() > self.until:      # that message is over
                self.main, self.asking = "", False
                self.serial += 1
            if not self.main:
                self.main, self.serial = text + "…", self.serial + 1
                self.sub = ""
            else:
                self.sub = text + "…"
            self.until = time.monotonic() + IDLE
        self._wake()

    def clear(self) -> None:
        with self._lock:
            self.until, self.asking, self.main, self.sub = 0.0, False, "", ""
        self._new.set()

    # ------------------------------------------------ its window (one thread owns it)
    def _wake(self) -> None:
        self._new.set()
        with self._lock:
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._run, name="ramai-typist", daemon=True)
                self.thread.start()

    def _run(self) -> None:
        try:
            overlay("RamAiTypist", self._loop, lambda h: setattr(self, "hwnd", h))
        except Exception:
            self.enabled = False             # a drawing problem must never stop a task
        finally:
            self.hwnd, self.visible = 0, False

    def own_window(self) -> bool:
        """RAM AI's own full window (or its side panel) is in front of you: the same words are already there."""
        dock = getattr(self.app, "dock", None)
        view = getattr(dock, "view", None)
        fg = u32.GetForegroundWindow()
        return view == "side" or bool(fg and view != "mini" and uia.is_ramai_window(fg))

    def _avoid(self, k: float) -> list[tuple[int, int, int, int]]:
        out = []
        at = getattr(getattr(self.app, "pointer", None), "at", None)
        if at:
            m = round(70 * k)
            out.append((at[0] - m, at[1] - m, at[0] + m, at[1] + m))
        dock = getattr(self.app, "dock", None)
        h = getattr(dock, "ramai", None)
        if h and getattr(dock, "view", None) == "mini" and not u32.IsIconic(wintypes.HWND(h)):
            r = wintypes.RECT()
            u32.GetWindowRect(wintypes.HWND(h), ctypes.byref(r))
            out.append((r.left, r.top, r.right, r.bottom))
        return out

    def _loop(self, hwnd, scale: float, pump) -> None:
        from .dock import work_area

        serial, t0, page, drawn, looked, covered = -1, 0.0, None, None, 0.0, False
        while pump():
            now = time.monotonic()
            with self._lock:
                want, main, sub, until = self.serial, self.main, self.sub, self.until
            if now - looked > 0.3:
                looked, covered = now, self.own_window()
            if not main or now > until or covered or not self.on():
                if self.visible:
                    u32.ShowWindow(hwnd, 0)
                    self.visible, drawn = False, None
                self._new.wait(0.3)
                self._new.clear()
                continue
            if want != serial:
                serial, t0, page = want, now, None
            if page is None or page.sub_wanted != sub:
                area = work_area(u32.GetForegroundWindow() or hwnd)
                page = Page(main, sub, scale, area[2] - area[0] - 40)
                page.sub_wanted, page.at = sub, place(page.size, area, self._avoid(scale), scale)
                drawn = None
            n = min(page.letters, int((now - t0) * SPEED) + 1)
            typing = n < page.letters
            if drawn != (n, typing):
                draw(hwnd, page.frame(n, typing), page.at)
                drawn = (n, typing)
            if not self.visible:
                u32.ShowWindow(hwnd, 4)
                self.visible = True
            u32.SetWindowPos(hwnd, wintypes.HWND(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)     # above a window that just opened
            self._new.wait(0.035 if typing else 0.3)
            self._new.clear()
