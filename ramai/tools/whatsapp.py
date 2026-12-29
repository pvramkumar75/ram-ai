"""WhatsApp: desktop app first, web (Playwright + Edge) only if the app is not installed.

Desktop driving reads the window with the built-in Windows OCR (local) because WhatsApp's WebView accessibility tree
is unreliable. Every step is verified on screen:
  search by name -> list ALL matching chats (duplicates kept) -> ask when ambiguous -> click the row ->
  confirm the chat HEADER shows that name -> click 'Type a message' -> type -> confirm the box holds exactly the text ->
  (approval) -> re-confirm header + text -> Enter -> confirm the box emptied and the new bubble shows the text.
Keystrokes are only sent while WhatsApp is the foreground window.
"""
from __future__ import annotations

import asyncio
import difflib
import hashlib
import re
import time
from typing import Literal

from pydantic import Field, field_validator

from .. import uia
from ..policy import PolicyError, Risk
from .base import Args, Registry, Tool

WA_TITLE = re.compile(r"^(\(\d+\)\s*)?WhatsApp$", re.I)
TIME_TOKEN = re.compile(
    r"\s+(\d{1,2}:\d{2}(?:\s?[ap]m)?|Yesterday|Today|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|"
    r"Mon|Tue|Wed|Thu|Fri|Sat|Sun|\d{1,2}/\d{1,2}/\d{2,4})(\s|$)", re.I)
LEFT_RATIO = 0.285  # fallback only: chat list width as a fraction of the (maximised) window
_split_cache: dict = {}


def find_split(h: int) -> int | None:
    """Screen x of the line between WhatsApp's chat list and the open chat. The list has a fixed width (and the user can
    drag it), so it is measured on screen: the first column right of 250 px that is one solid colour top to bottom while
    the column just right of it differs. Cached per window position/size."""
    from .. import capture

    try:
        l, t, r, b = uia.rect(uia.root(h))
    except Exception:
        return None
    key = (h, l, t, r, b)
    if key in _split_cache:
        return _split_cache[key]
    found = None
    try:
        img, rc = capture.capture_window(h)
        img = img.convert("RGB")
        W, H = img.size
        px = img.load()
        ys = list(range(int(H * 0.25), int(H * 0.9), 6))

        def close(a, c, tol):
            return sum(abs(p - q) for p, q in zip(a, c)) <= tol

        for x in range(250, min(W - 3, int(W * 0.7))):
            col = [px[x, y] for y in ys]
            base = max(set(col), key=col.count)
            if sum(close(c, base, 12) for c in col) < 0.9 * len(col):
                continue
            if sum(not close(px[x + 2, y], c, 6) for y, c in zip(ys, col)) >= 0.6 * len(col):
                found = rc[0] + x + 1
                break
    except Exception:
        found = None
    if len(_split_cache) > 20:
        _split_cache.clear()
    _split_cache[key] = found
    return found


def find_wa_window() -> int | None:
    """The desktop app's top-level window. Title may carry an unread count, e.g. '(118) WhatsApp'. Never a browser tab."""
    best = None
    for h, t in uia.windows():
        if WA_TITLE.match(t.strip()) and not uia.is_browser_title(t):
            if uia.classname(h) == "WinUIDesktopWin32WindowClass":
                return h
            best = best or h
    return best


def parse_title(row_name: str) -> str:
    """Accessible row names look like 'Ravi 3:04 pm Shipment status…' -> 'Ravi' (used by tests / fallbacks)."""
    m = TIME_TOKEN.search(row_name)
    return (row_name[: m.start()] if m else row_name).strip()


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", (s or "").lower())).strip()


def same_name(a: str, b: str) -> bool:
    x, y = _norm(a).replace(" ", ""), _norm(b).replace(" ", "")
    return bool(x) and (x == y or difflib.SequenceMatcher(None, x, y).ratio() >= 0.85)


def chat_key(s: str) -> str:
    """A chat name for exact comparison: '@me (You)' == '@me' == 'me'; case and spacing ignored."""
    return _norm(re.sub(r"\s*\(you\)\s*$", "", (s or "").strip(), flags=re.I)).replace(" ", "")


def row_title(row_name: str) -> str:
    """An accessible chat-list row is named '[3 unread messages ]<title> <time> <preview>' -> '<title>'."""
    s = re.sub(r"^\d+\s+unread\s+messages?\s+", "", (row_name or "").strip(), flags=re.I)
    m = TIME_TOKEN.search(" " + s)
    return (s[: m.start() - 1] if m else s).strip()


def match_rows(query: str, rows: list[dict]) -> list[dict]:
    toks = _norm(query).split()
    return [r for r in rows if r.get("title") and all(t in _norm(r["title"]) for t in toks)]


def pick(query: str, rows: list[dict], choice: int | None = None) -> tuple[dict | None, list[dict]]:
    """Choose a chat row by name. Duplicated names are NOT merged: two chats called 'Ravi' => ask the user."""
    m = match_rows(query, rows)
    if choice is not None:
        if not 1 <= choice <= len(m):
            raise PolicyError(f"choice {choice} is out of range; there are {len(m)} matching chats")
        return m[choice - 1], m
    exact = [r for r in m if _norm(r["title"]) == _norm(query)]
    if len(exact) == 1:
        return exact[0], m
    if len(m) == 1:
        return m[0], m
    return None, m


def choose(query: str, titles: list[str]) -> tuple[str | None, list[str]]:
    row, m = pick(query, [{"title": t} for t in titles])
    return (row["title"] if row else None), [r["title"] for r in m]


def describe(rows: list[dict]) -> list[dict]:
    return [{"choice": i + 1, "title": r["title"], "last_activity": r.get("time", ""), "preview": r.get("preview", "")[:70]}
            for i, r in enumerate(rows)]


def type_lines(text: str, ctx):
    """Type text; newlines become Shift+Enter (plain Enter would SEND in WhatsApp)."""
    import pyautogui

    from .computer import type_unicode

    for i, line in enumerate(text.split("\n")):
        if i:
            pyautogui.hotkey("shift", "enter")
        if line:
            type_unicode(line, ctx, 0.003)


# ------------------------------------------------------------------ clipboard read-back of the focused message box
def _clip_get() -> str | None:
    import win32clipboard as cb

    for _ in range(8):
        try:
            cb.OpenClipboard()
            break
        except Exception:
            time.sleep(0.03)
    else:
        return None
    try:
        return cb.GetClipboardData(cb.CF_UNICODETEXT) if cb.IsClipboardFormatAvailable(cb.CF_UNICODETEXT) else None
    except Exception:
        return None
    finally:
        cb.CloseClipboard()


def _clip_set(s: str | None) -> None:
    import win32clipboard as cb

    for _ in range(8):
        try:
            cb.OpenClipboard()
            break
        except Exception:
            time.sleep(0.03)
    else:
        return
    try:
        cb.EmptyClipboard()
        if s is not None:
            cb.SetClipboardData(cb.CF_UNICODETEXT, s)
    finally:
        cb.CloseClipboard()


_BULLET = re.compile(r"(?m)^[ \t]*[-*\u2022\u2013\u2014][ \t]+")


def _clean(s: str | None) -> str:
    """Normalise for 'is this the same message': whitespace and bullet style ('- ', '* ', '• ') are not differences."""
    t = (s or "").replace("\r", "")
    t = _BULLET.sub("• ", t)
    return re.sub(r"\s+", " ", t).strip()


def first_difference(a: str, b: str) -> str:
    x, y = _clean(a), _clean(b)
    i = next((k for k in range(min(len(x), len(y))) if x[k] != y[k]), min(len(x), len(y)))
    return f"at character {i}: intended …{x[max(0, i - 25):i + 35]!r}… but box has …{y[max(0, i - 25):i + 35]!r}… (lengths {len(x)} vs {len(y)})"


def read_box() -> str:
    """Text in the focused message box ('' if empty) via select-all + copy. Restores the user's clipboard."""
    import uuid

    import pyautogui

    saved = _clip_get()
    sentinel = "RAMAI-" + uuid.uuid4().hex
    _clip_set(sentinel)
    got = None
    try:
        pyautogui.hotkey("ctrl", "a")
        time.sleep(0.08)
        pyautogui.hotkey("ctrl", "c")
        # long texts take a moment to reach the clipboard: wait until it changes and is stable
        end, last = time.time() + 2.0, None
        while time.time() < end:
            time.sleep(0.12)
            cur = _clip_get()
            if cur not in (None, sentinel) and cur == last:
                break
            last = cur
        got = _clip_get()
        pyautogui.press("end")
        pyautogui.hotkey("ctrl", "end")
    finally:
        _clip_set(saved)
    return "" if got in (None, sentinel) else got


def paste_text(text: str) -> None:
    """Insert text with Ctrl+V (exact, fast; no list auto-formatting, newlines never send). Restores the user's clipboard."""
    import pyautogui

    saved = _clip_get()
    _clip_set(text.replace("\r\n", "\n").replace("\n", "\r\n"))
    try:
        time.sleep(0.05)
        pyautogui.hotkey("ctrl", "v")
        time.sleep(0.25 + min(1.5, len(text) / 4000))
    finally:
        _clip_set(saved)


DATE_CHIP = re.compile(r"^(today|yesterday|monday|tuesday|wednesday|thursday|friday|saturday|sunday|\d{1,2}/\d{1,2}/\d{2,4}|"
                       r"\d{1,2} [a-z]{3,9},? \d{4})$", re.I)
TIME_ONLY = re.compile(r"^\d{1,2}:\d{2}\s?(?:[ap]m)?\b.{0,4}$", re.I)
TIME_TAIL = re.compile(r"\s+(\d{1,2}:\d{2}\s?[ap]m)\b.{0,4}$", re.I)


def bubble_side(shot, ln) -> str:
    """Who a message line belongs to, from the colour of the bubble behind it: green = the user's own (outgoing), white or
    dark grey = the other person's. OCR alone cannot tell, and mixing the two up gives a wrong summary."""
    if not shot:
        return ""
    img, rc = shot
    x0, y0 = ln.x - rc[0] - 7, ln.cy - rc[1]
    px = img.load()
    pts = []
    for dx in (-2, 0, 2):
        for dy in (-2, 0, 2):
            x, y = x0 + dx, y0 + dy
            if 0 <= x < img.width and 0 <= y < img.height:
                pts.append(px[x, y])
    if not pts:
        return ""
    r, g, b = (sorted(p[i] for p in pts)[len(pts) // 2] for i in range(3))
    return "you" if (g - r >= 12 and g - b >= 6) else "them"


def classify_messages(lines, shot, limit: int = 15) -> list[dict]:
    """OCR lines of the open conversation -> messages with who sent them and when (latest last)."""
    out: list[dict] = []
    if shot:
        shot = (shot[0].convert("RGB"), shot[1])  # once, not per line
    for ln in sorted(lines, key=lambda x: x.y):
        t = ln.text.strip()
        if not t:
            continue
        prev = out[-1] if out else None
        if TIME_ONLY.match(t):
            if prev and prev["from"] in ("you", "them", "unknown") and "time" not in prev:
                prev["time"] = t.split()[0] + (" " + t.split()[1] if len(t.split()) > 1 and t.split()[1].lower() in ("am", "pm") else "")
            continue
        if DATE_CHIP.match(t):
            out.append({"from": "system", "text": t})
            continue
        side = bubble_side(shot, ln) or "unknown"
        tm = TIME_TAIL.search(t)
        if tm:
            t = t[: tm.start()].strip()
        if prev and prev["from"] == side and "time" not in prev and ln.y - prev["_y"] <= 1.8 * max(ln.h, 18):
            prev["text"] += "\n" + t
            prev["_y"] = ln.y
        else:
            out.append({"from": side, "text": t, "_y": ln.y})
        if tm:
            out[-1]["time"] = tm.group(1)
    for m in out:
        m.pop("_y", None)
    return out[-limit:]


RECOVERABLE = re.compile(r"chat list not visible|cannot confirm|brought to the front|did not finish loading|message box|"
                         r"no whatsapp chat matches|window not found", re.I)
STAMP = re.compile(r"\d{1,2}\s?[-/.]\s?\d{1,2}\s?[-/.]\s?\d{2,4}\s+\d{1,2}\s?:\s?\d{2}(?:\s?:\s?\d{2})?(?:\s?[AP]\.?M\.?)?", re.I)


DATE_ONLY = re.compile(r"\d{1,2}\s?[-/.]\s?\d{1,2}\s?[-/.]\s?\d{2,4}")
FILTER_CHIP = re.compile(r"^(all|unread( \d+)?|favou?rites( \d+)?|groups( \d+)?)$")
CLOCK = re.compile(r"(\d{1,2})\s?[:.]\s?(\d{2})\s*([ap])\.?\s?m", re.I)
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def clock24(t: str) -> str | None:
    """'6:03 pm' -> '18:03'. Without am/pm the time is ambiguous: None."""
    m = CLOCK.search(t or "")
    if not m or not (1 <= int(m.group(1)) <= 12 and int(m.group(2)) < 60):
        return None
    return f"{int(m.group(1)) % 12 + (12 if m.group(3).lower() == 'p' else 0):02d}:{m.group(2)}"


def day_month(text: str) -> str | None:
    """'30-11-26 ...' / '30/11/2026' (day first) -> '30 Nov'."""
    m = re.search(r"(\d{1,2})\s?[-/.]\s?(\d{1,2})\s?[-/.]\s?\d{2,4}", text or "")
    if not m or not (1 <= int(m.group(1)) <= 31 and 1 <= int(m.group(2)) <= 12):
        return None
    return f"{int(m.group(1))} {MONTHS[int(m.group(2)) - 1]}"


def reread_stamp(shot, ln) -> str | None:
    """Windows OCR sometimes drops the clock time of a list's timestamp ('26-11-26 PM'); the same pixels stretched wider
    read completely. Several stretches are tried and the reading they agree on is used."""
    if not shot:
        return None
    from PIL import Image, ImageOps

    from .. import ocr

    img, rc = shot
    x0, y0 = ln.x - rc[0] - 6, ln.y - rc[1] - 6
    strip = img.crop((max(0, x0), max(0, y0), min(img.width, x0 + 330), min(img.height, y0 + ln.h + 14))).convert("RGB")
    if strip.width < 20 or strip.height < 8:
        return None
    back = strip.getpixel((strip.width - 1, strip.height - 1))
    seen: list[str] = []
    for fx, fy in ((4, 3), (3, 2), (5, 3), (4, 2)):
        big = ImageOps.expand(strip.resize((strip.width * fx, strip.height * fy), Image.LANCZOS), 40, fill=back)
        m = STAMP.search(" ".join(x.text for x in ocr.read_image(big)))
        if m:
            value = re.sub(r"\s+", " ", m.group(0)).strip()
            if value in seen:
                return value
            seen.append(value)
    return seen[0] if len(seen) == 1 else None     # two different readings: do not guess


def complete_stamp(found: dict, lines, shot, marker: str) -> dict:
    """Fill in a list's timestamp when the ordinary reading lost its time part."""
    if not found.get("found") or found.get("stamp"):
        return found
    mk = _squash(marker)
    at = next((i for i in range(len(lines) - 1, -1, -1) if mk in _squash(lines[i].text)), None)
    if at is None:
        return found
    for ln in reversed(lines[max(0, at - 5): at]):
        if DATE_ONLY.search(ln.text):
            return {**found, "stamp": reread_stamp(shot, ln)}
    return found


def same_bubble(shot, x: int, y1: int, y2: int) -> bool:
    """Is the strip at screen column x from y1 down to y2 one unbroken message bubble? A gap of chat wallpaper (a different
    shade) means a bubble ended in between."""
    if not shot:
        return True
    img, rc = shot
    cx, a, b = x - rc[0], max(0, y1 - rc[1] + 4), min(img.height - 1, y2 - rc[1])
    if not 0 <= cx < img.width or a >= img.height:
        return False
    px = img.load()
    base = px[cx, a]
    return all(sum(abs(p - q) for p, q in zip(px[cx, y], base)) <= 14 for y in range(a, b, 2))


def arrival_time(lines, shot, line: str, anchor: int | None, bottom: int) -> tuple[str, str | None, int | None]:
    """The time WhatsApp prints at the bottom of the bubble that holds `line` ('Copper 12275 (+10)').
    Returns (status, 'HH:MM' or None, anchor column). status: 'found'; 'open' = the bubble continues below the visible
    area; 'lost' = it ended without a readable time (never take the next message's time instead)."""
    ordered = sorted(lines, key=lambda q: q.y)
    want = _squash(line)
    mine = [q for q in ordered if _squash(q.text).startswith(want)]
    if mine:
        start, anchor = mine[-1].y, mine[-1].x - 7
    elif anchor is not None and ordered:
        start = ordered[0].y          # the line itself has scrolled off the top; follow the same bubble downwards
    else:
        return "lost", None, anchor
    for q in ordered:
        t = q.text.strip()
        if q.y <= start or not (TIME_ONLY.match(t) or TIME_TAIL.search(t)) or DATE_ONLY.search(t):
            continue
        value = clock24(t)
        if value and same_bubble(shot, anchor, start, q.y):
            return "found", value, anchor
        return "lost", None, anchor
    return ("open" if same_bubble(shot, anchor, start, bottom) else "lost"), None, anchor


def truncated(name: str) -> bool:
    return (name or "").rstrip().endswith(("...", "…"))


def _squash(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def extract_block(messages: list[dict], marker: str, line_start: str) -> dict:
    """In the NEWEST price list (the last line containing `marker`): the line starting with `line_start`
    ('Copper 11918 (-29)') and the list's timestamp. Never falls back to an older list."""
    msgs = [m for m in messages if m.get("from") != "system"]
    pairs = [(i, x.strip()) for i, m in enumerate(msgs) for x in (m.get("text") or "").split("\n") if x.strip()]
    lines = [x for _, x in pairs]
    mk = _squash(marker)
    at = next((i for i in range(len(lines) - 1, -1, -1) if mk in _squash(lines[i])), None)
    if at is None:
        return {"found": False, "seen_marker": False, "reason": f"no message containing '{marker}' is visible"}
    pat = re.compile(rf"^\W*{re.escape(line_start)}\b\s*[:\-]?\s*(\d[\d.,]*)\s*\(\s*([+\-−–]?\s?\d[\d.,]*)\s*\)", re.I)
    hit = next(((j, m) for j, m in ((j, pat.match(lines[j])) for j in range(at + 1, min(at + 15, len(lines)))) if m), None)
    val = hit[1] if hit else None
    if not val:
        return {"found": False, "seen_marker": True, "reason": f"the newest '{marker}' message has no readable '{line_start}' line"}
    stamp = next((m.group(0) for m in (STAMP.search(x) for x in reversed(lines[max(0, at - 6): at + 1])) if m), None)
    change = val.group(2).replace(" ", "").replace("−", "-").replace("–", "-")
    day = next((d for d in (day_month(x) for x in reversed(lines[max(0, at - 6): at + 1])) if d), None)
    return {"found": True, "seen_marker": True, "line": f"{line_start} {val.group(1)} ({change})", "stamp": stamp, "day": day}


# ================================================================== desktop backend (OCR + keyboard)
class Desktop:
    def __init__(self, app):
        self.app = app
        self.h = None
        self.typed = ""   # the last text RAM AI put in a message box: only that may be cleared without asking

    # ---------------- window
    def full_view(self):
        """WhatsApp maximised, nothing on top of it, and no longer moving - the only layout that is read and clicked."""
        from .. import view

        dock = getattr(self.app, "dock", None)
        try:
            if dock:
                dock.make_room(self.h)
            else:
                uia.user32.ShowWindow(self.h, view.SW_MAXIMIZE)
                view.clear_view(self.h)
            view.wait_stable(self.h)
        except Exception:
            uia.user32.ShowWindow(self.h, 3)

    def heal(self):
        """Put WhatsApp back into a clean state after a failed step: close side panels / search, full view again."""
        import pyautogui

        self.h = find_wa_window() or self.h
        if not self.h:
            return
        self.full_view()
        self.fg_guard()
        pyautogui.press("escape")
        time.sleep(0.2)
        pyautogui.press("escape")
        time.sleep(0.3)
        self.reset_search()
        _split_cache.clear()

    def fg_guard(self):
        if not self.h or not uia.user32.IsWindow(self.h):
            raise PolicyError("WhatsApp window not found")
        from .. import view

        view.unpark_mouse()
        if uia.user32.GetForegroundWindow() != self.h:
            dock = getattr(self.app, "dock", None)
            uia.focus_window(self.h)
            if not uia.wait_for(lambda: uia.user32.GetForegroundWindow() == self.h, 1.5, 0.05):
                moved = view.free_foreground(self.h)
                if moved and dock and moved not in dock.minimized:
                    dock.minimized.append(moved)
                if moved:
                    uia.focus_window(self.h)
            # The user is busy in another window: wait for a pause, then try again - instead of failing the whole task because
            # someone was typing at that moment. Shorter than the tools' own 60 s limit, or the reason would be lost.
            end = time.time() + 35
            blocker = ""
            while uia.user32.GetForegroundWindow() != self.h and time.time() < end:
                blocker = view.title_of(uia.user32.GetForegroundWindow()) or blocker
                view.close_flyout()
                time.sleep(1.0)
                if not uia.user32.IsWindow(self.h):
                    raise PolicyError("WhatsApp window not found")
                if view.idle_seconds() >= 3:
                    moved = view.free_foreground(self.h)
                    if moved and dock and moved not in dock.minimized:
                        dock.minimized.append(moved)
                    uia.focus_window(self.h)
                    uia.wait_for(lambda: uia.user32.GetForegroundWindow() == self.h, 1.5, 0.05)
            if uia.user32.GetForegroundWindow() != self.h:
                who = f"'{blocker[:60]}' keeps the front" if blocker else "another window has focus"
                raise PolicyError(f"WhatsApp could not be brought to the front ({who}). Nothing typed. "
                                  "Please don't use the keyboard/mouse while RAM AI works in WhatsApp, then retry.")

    def geom(self):
        l, t, r, b = uia.rect(uia.root(self.h))
        L, T = max(l, 0), max(t, 0)
        split = find_split(self.h) or (l + int((r - l) * LEFT_RATIO))
        return L, T, r, b, split

    def ocr_left(self):
        from .. import ocr

        L, T, r, b, split = self.geom()
        return ocr.read_region(L, T, split, b, scale=1.5)

    def window_image(self):
        """WhatsApp's OWN pixels (PrintWindow), so another window on top (RAM AI itself, a chat app...) cannot hide or
        corrupt what is read. None when the window cannot be captured (minimised, or the GPU gives a black frame)."""
        from .. import capture

        try:
            got = capture.capture_window(self.h)
            if not got:
                return None
            img, rc = got
            if img.convert("L").getextrema()[1] < 8:
                return None
            return img, rc
        except Exception:
            return None

    def read_area(self, left: int, top: int, right: int, bottom: int, scale: float = 1.0, shot=None):
        """OCR a screen rectangle of the WhatsApp window: from the window's own pixels first, the live screen as fallback."""
        from .. import ocr

        shot = shot or self.window_image()
        if shot:
            img, rc = shot
            try:
                crop = img.crop((max(0, left - rc[0]), max(0, top - rc[1]), min(img.width, right - rc[0]), min(img.height, bottom - rc[1])))
                if crop.width > 5 and crop.height > 5:
                    lines = ocr.read_image(crop, left, top, scale)
                    if lines:
                        return lines
            except Exception:
                pass
        return ocr.read_region(left, top, right, bottom, scale=scale)

    def ocr_header(self):
        L, T, r, b, split = self.geom()
        for _ in range(3):  # retry: the window may still be repainting right after a focus switch
            lines = sorted(self.read_area(split + 5, T + 25, r - 200, T + 130, scale=2.0), key=lambda x: x.y)
            if lines:
                return lines[0].text
            time.sleep(0.15)
        return ""

    def uia_chat_name(self) -> str | None:
        """The open chat's name straight from Windows' accessibility tree - exact, needs no OCR: the message box is named
        'Type a message to <name>' and the header button 'Contact info <name>' (groups: 'Group info <name>')."""
        try:
            root = uia.root(self.h)
            for el in uia.find_all(root, ctype="edit"):
                m = re.match(r"^type a message to\s+(.+)$", uia.name_of(el).strip(), re.I)
                if m:
                    return m.group(1).strip()
            for el in uia.find_all(root, ctype="button"):
                m = re.match(r"^(?:contact|group|business) info\s+(.+)$", uia.name_of(el).strip(), re.I)
                if m:
                    return m.group(1).strip()
        except Exception:
            pass
        return None

    def header_ok(self, expect: str) -> str | None:
        """Is `expect` the chat that is open? True if Windows' own name for it, or an OCR of the header (from the window's
        pixels, then from the screen), matches. Returns the name that matched."""
        for get in (self.uia_chat_name, self.ocr_header):
            try:
                n = get()
            except Exception:
                n = None
            if n and same_name(n, expect):
                return n
        return None

    def header_seen(self) -> str:
        """What the header shows now, for error messages."""
        try:
            return self.uia_chat_name() or self.ocr_header() or "(nothing readable)"
        except Exception:
            return "(nothing readable)"

    def ocr_bottom(self):
        L, T, r, b, split = self.geom()
        return self.read_area(split + 5, b - 110, r, b, scale=2.0)

    def conversation_shot(self, scale: float = 1.5):
        """(lines, shot): the visible conversation as OCR lines, plus the window picture they were read from."""
        L, T, r, b, split = self.geom()
        shot = self.window_image()
        return sorted(self.read_area(split + 5, T + 120, r, b - 90, scale=scale, shot=shot), key=lambda x: x.y), shot

    def wheel(self, notches: int):
        """Scroll the open conversation (negative = towards the newest message)."""
        import pyautogui

        L, T, r, b, split = self.geom()
        self.fg_guard()
        pyautogui.moveTo((split + r) // 2, (T + b) // 2)
        pyautogui.scroll(notches * 120)
        time.sleep(0.35)

    def ocr_conversation(self):
        return self.conversation_shot()[0]

    def scroll_to_newest(self, ctx) -> None:
        """To the very bottom of the open chat: scroll down until the text on screen stops changing."""
        before = None
        for _ in range(10):
            if ctx.stopped():
                raise PolicyError("Stopped by user")
            self.wheel(-25)
            now = [x.text for x in self.ocr_conversation()]
            if now == before:
                return
            before = now

    def bubble_bottom(self) -> int:
        L, T, r, b, split = self.geom()
        return b - 100

    def received_time(self, line: str, ctx) -> str | None:
        """Scroll down along the bubble holding `line` until its time (bottom right) is on screen; two readings must agree."""
        anchor = None
        for _ in range(25):
            if ctx.stopped():
                raise PolicyError("Stopped by user")
            lines, shot = self.conversation_shot()
            status, value, anchor = arrival_time(lines, shot, line, anchor, self.bubble_bottom())
            if status == "found":
                lines2, shot2 = self.conversation_shot(scale=2.2)
                s2, v2, _a = arrival_time(lines2, shot2, line, anchor, self.bubble_bottom())
                return value if v2 in (None, value) else None
            if status == "lost":
                lines2, shot2 = self.conversation_shot(scale=2.2)
                status, value, anchor = arrival_time(lines2, shot2, line, anchor, self.bubble_bottom())
                if status != "open":
                    return value
            self.wheel(-1)
        return None

    def extract(self, source: str, marker: str, line_start: str, ctx, need: str = "stamp") -> dict:
        """Open `source`, go to the newest message, and read the newest `marker` list - scrolling up only as far as needed.
        The value is accepted only when two separate readings agree, and an OLDER list is never accepted in place of the
        newest one that was seen."""
        title = self.open_chat(source, ctx)
        self.scroll_to_newest(ctx)
        found = {"found": False, "reason": "nothing read"}
        newest, cut_off = None, 0
        for _step in range(20):
            if ctx.stopped():
                raise PolicyError("Stopped by user")
            lines, shot = self.conversation_shot()
            found = extract_block(classify_messages(lines, shot, 200), marker, line_start)
            if need == "stamp":
                found = complete_stamp(found, lines, shot, marker)
            if found["found"]:
                if newest and found["line"] != newest:
                    found = {"found": False, "reason": f"the timestamp of the newest list ('{newest}') could not be read"}
                    break
                newest = found["line"]
                lines2, shot2 = self.conversation_shot(scale=2.2)
                again = extract_block(classify_messages(lines2, shot2, 200), marker, line_start)
                if need == "stamp":
                    again = complete_stamp(again, lines2, shot2, marker)
                wanted = "stamp" if need == "stamp" else "day"
                if again.get("line") == found["line"] and found.get(wanted) and again.get(wanted) in (None, found[wanted]):
                    if need == "stamp":
                        return {**found, "chat": title}
                    received = self.received_time(found["line"], ctx)
                    if received:
                        return {**found, "received": received, "chat": title}
                    found = {"found": False, "reason": f"the received time of '{found['line']}' could not be read"}
                    break
                cut_off += 1
                if cut_off > 4:
                    found = {"found": False, "reason": f"could not read '{newest}' and its timestamp the same way twice"}
                    break
                self.wheel(1)    # shift the text a little and read again
                continue
            more = [x for x in lines if "read more" in x.text.lower()]
            if found.get("seen_marker") and more:
                import pyautogui

                self.fg_guard()
                pyautogui.click(more[-1].cx, more[-1].cy)
                time.sleep(0.5)
                continue
            if found.get("seen_marker"):
                cut_off += 1
                if cut_off > 4:
                    break
                self.wheel(-2)   # the list is cut off at the bottom edge: nudge it into view
            else:
                self.wheel(3)    # further back in the chat, in steps small enough never to jump over a list
        return {"seen_marker": found.get("seen_marker"), "found": False, "chat": title,
                "reason": found.get("reason") or f"the newest list could not be read completely"}

    def ensure(self):
        import subprocess

        h = find_wa_window()
        if not h:
            apps = self.app.start_apps.find("WhatsApp")
            if not apps:
                raise PolicyError("The WhatsApp desktop app is not installed")
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{apps[0]['AppID']}"], creationflags=0x08000000)
            h = uia.wait_for(find_wa_window, 20, 0.2)
        if not h:
            raise PolicyError("Could not open the WhatsApp desktop app window")
        self.h = h
        self.full_view()
        self.fg_guard()
        self.full_view()  # again once it is in front: anything still on top of it is now moved away
        end = time.time() + 30
        while time.time() < end:
            lines = self.ocr_left()
            txt = " | ".join(_norm(x.text) for x in lines)
            if any(_norm(x.text) == "chats" for x in lines):
                return h
            if any(k in txt for k in ("scan", "qr code", "link with phone", "log in")):
                raise PolicyError("WhatsApp desktop is showing its link-device/QR screen. Please link it from your phone, then retry.")
            time.sleep(0.4)
            self.fg_guard()
        raise PolicyError("WhatsApp did not finish loading (no chat list visible after 30 s). Check the WhatsApp window.")

    # ---------------- chat list
    def parse_rows(self, lines) -> list[dict]:
        heads = sorted([x for x in lines if _norm(x.text) == "chats"], key=lambda x: x.y)
        if not heads:
            return []
        hx = heads[0].x  # column of the 'Chats' title and section headings
        # ONLY the filter chips under the search box. A message preview such as "All set, ..." or "Unread ..." further down
        # must never be mistaken for one: that would throw away every result above it (including the chat being searched).
        filt = [x for x in lines if FILTER_CHIP.match(_norm(x.text)) and heads[0].y < x.y < heads[0].y + 230]
        start_y = (max(x.y for x in filt) + 25) if filt else heads[0].y + 120
        section_heads = sorted([x for x in lines if abs(x.x - hx) < 18 and x.y > start_y - 30], key=lambda x: x.y)
        title_col = [x for x in lines if hx + 45 < x.x < hx + 140 and x.y > start_y]
        right_col = [x for x in lines if x.x > hx + 220]
        rows = []
        for ln in sorted(title_col, key=lambda x: x.y):
            sec = [s for s in section_heads if s.y < ln.y]
            section = _norm(sec[-1].text) if sec else "chats"
            if section.startswith("messages"):
                continue  # message-content hits are not chats with that name
            tm = next((x for x in right_col if abs(x.cy - ln.cy) <= 10), None)
            prev = rows[-1] if rows else None
            below_prev = prev and 12 < ln.y - prev["y"] < 48
            if tm or (section.startswith("contacts") and not below_prev):
                # OCR splits highlighted text ("Ravi" + "Personal"): join pieces on the same row, left of the time
                limit = tm.x if tm else hx + 400
                parts = sorted([x for x in lines if abs(x.cy - ln.cy) <= 7 and ln.x < x.x < limit], key=lambda x: x.x)
                title = " ".join([ln.text.strip()] + [x.text.strip() for x in parts])
                rows.append({"title": title, "time": tm.text if tm else "", "preview": "", "cx": ln.cx, "cy": ln.cy, "y": ln.y,
                             "section": section})
            elif below_prev and not prev["preview"]:
                prev["preview"] = ln.text.strip()
        return rows

    def search(self, query: str, ctx) -> list[dict]:
        import pyautogui

        from .computer import type_unicode

        self.ensure()
        lines = self.ocr_left()
        heads = sorted([x for x in lines if _norm(x.text) == "chats"], key=lambda x: x.y)
        if not heads:
            raise PolicyError("Chat list not visible")
        rows = []
        for attempt in range(2):  # WhatsApp is sometimes slow to show results (busy, just woke up): type once more and wait longer
            self.fg_guard()
            pyautogui.click(heads[0].x + 140, heads[0].cy + 66)  # the search box under the 'Chats' title
            time.sleep(0.15)
            self.fg_guard()
            pyautogui.hotkey("ctrl", "a")
            pyautogui.press("backspace")
            type_unicode(query, ctx, 0.004)
            last, rows = None, []
            end = time.time() + (4 if attempt == 0 else 7)
            while time.time() < end:
                time.sleep(0.3)
                rows = self.parse_rows(self.ocr_left())
                key = [(r["title"], r["time"]) for r in rows]
                if key and key == last:
                    break
                last = key
            rows = match_rows(query, self.refine_titles(rows))
            if rows:
                break
        try:
            for r in rows:
                if not truncated(r["title"]):   # 'Daily Price Upd...' is not a name: saving it poisons later searches
                    self.app.people.note(wa_title=r["title"], source="whatsapp")
        except Exception:
            pass
        return rows

    def refine_titles(self, rows: list[dict]) -> list[dict]:
        """WhatsApp paints the matching letters of search results in green and a whole-panel OCR often drops them
        ('Suresh Babu' -> 'u Ram'). Reading each title row on its own gets the full name."""
        from .. import ocr

        L, T, r, b, split = self.geom()
        for row in rows[:10]:
            try:
                lines = ocr.read_region(max(L, row["cx"] - 160), row["cy"] - 13, split, row["cy"] + 13, scale=2.0)
            except Exception:
                continue
            best = max(lines, key=lambda x: len(x.text), default=None)
            if best is None:
                continue
            text = TIME_TOKEN.sub(" ", " " + best.text + " ").strip() if TIME_TOKEN.search(" " + best.text) else best.text.strip()
            if len(_norm(text)) > len(_norm(row["title"])) and (_norm(row["title"])[-4:] in _norm(text) or not row["title"]):
                row["title"] = text
        return rows

    def list_rows(self) -> list[dict]:
        """The chats WhatsApp has loaded in its chat list, read from Windows' accessibility tree (exact names, no OCR,
        ~10 ms): [{'title', 'cx', 'cy', 'visible'}], top to bottom; 'visible' = fully inside the list on screen, so it can
        be clicked. [] if the list cannot be read."""
        try:
            u, U = uia.uia(), uia.U
            grid = uia.root(self.h).FindFirst(U.TreeScope_Descendants, u.CreateAndCondition(
                u.CreatePropertyCondition(U.UIA_ControlTypePropertyId, U.UIA_DataGridControlTypeId),
                u.CreatePropertyCondition(U.UIA_NamePropertyId, "Chat list")))
            if not grid:
                return []
            kids = grid.FindAll(U.TreeScope_Children, u.CreateTrueCondition())
            gt, gb = self.list_area()
            out = []
            for i in range(kids.Length):
                el = kids.GetElement(i)
                title = row_title(uia.name_of(el))
                l, t, r, b = uia.rect(el)
                if title and r - l > 50:
                    out.append({"title": title, "cx": (l + r) // 2, "cy": (t + b) // 2,
                                "visible": t >= gt - 2 and b <= gb + 2 and b - t > 10})
            return sorted(out, key=lambda x: x["cy"])
        except Exception:
            return []

    def list_area(self) -> tuple[int, int]:
        """(top, bottom) of the part of the chat list that is really on the screen. WhatsApp reports its list as one box as
        tall as ALL chats together (tens of thousands of pixels), so a chat far below looked 'visible': the click then
        landed on the bottom edge of the screen - the taskbar's Search button, which opened Windows Search over WhatsApp."""
        from .. import dock

        L, T, r, b, split = self.geom()
        top = T + 290                              # below title, search box and filter chips
        try:
            u, U = uia.uia(), uia.U
            box = uia.root(self.h).FindFirst(U.TreeScope_Descendants, u.CreateAndCondition(
                u.CreatePropertyCondition(U.UIA_ControlTypePropertyId, U.UIA_EditControlTypeId),
                u.CreatePropertyCondition(U.UIA_NamePropertyId, "Search or start a new chat")))
            if box:
                l2, t2, r2, b2 = uia.rect(box)
                if b2 > t2 > T:
                    top = b2 + round((b2 - t2) * 1.35)       # the row of chips is about as high as the box
        except Exception:
            pass
        return top, min(b, dock.work_area(self.h)[3])

    def bring_into_view(self, title: str) -> bool:
        """Ask WhatsApp itself to scroll its list to this chat: exact, and without the mouse."""
        el = self.row_element(title)
        try:
            pat = el.GetCurrentPattern(uia.U.UIA_ScrollItemPatternId) if el else None
            if pat:
                pat.QueryInterface(uia.U.IUIAutomationScrollItemPattern).ScrollIntoView()
                return True
        except Exception:
            pass
        return False

    def row_element(self, title: str):
        """The accessibility element of the one chat with exactly this name, or None."""
        try:
            u, U = uia.uia(), uia.U
            grid = uia.root(self.h).FindFirst(U.TreeScope_Descendants, u.CreateAndCondition(
                u.CreatePropertyCondition(U.UIA_ControlTypePropertyId, U.UIA_DataGridControlTypeId),
                u.CreatePropertyCondition(U.UIA_NamePropertyId, "Chat list")))
            kids = grid.FindAll(U.TreeScope_Children, u.CreateTrueCondition()) if grid else None
            hits = [el for el in (kids.GetElement(i) for i in range(kids.Length if kids else 0))
                    if chat_key(row_title(uia.name_of(el))) == chat_key(title)]
            return hits[0] if len(hits) == 1 else None
        except Exception:
            return None

    def exact_row(self, query: str) -> dict | None:
        """A visible chat whose name is exactly `query` ('@me (You)', '@me' and 'me' are the same) - only when it is the
        only one, so nothing is guessed."""
        import pyautogui

        k = chat_key(query)
        if not k:
            return None
        for turn in range(12):
            rows = self.rest_rows()
            hits = [r for r in rows if chat_key(r["title"]) == k]
            if len(hits) != 1:
                return None
            row = hits[0]
            if row["visible"]:
                return row
            # loaded but scrolled out of view: let WhatsApp bring it into view, else turn the wheel towards it
            if turn < 2 and self.bring_into_view(row["title"]):
                time.sleep(0.35)
                continue
            L, T, r, b, split = self.geom()
            self.fg_guard()
            far = row["cy"] - (T + b) // 2
            pyautogui.moveTo((L + split) // 2, (T + b) // 2)
            pyautogui.scroll((-1 if far > 0 else 1) * 120 * max(1, min(8, abs(far) // 110)))
            time.sleep(0.35)
        return None

    def rest_rows(self) -> list[dict]:
        """list_rows() once the list has stopped gliding: it scrolls smoothly, and a position read on the way is already
        wrong when the click lands."""
        rows, last = [], None
        for _ in range(10):
            rows = self.list_rows()
            seen = [(r["title"], r["cy"]) for r in rows]
            if seen == last:
                break
            last = seen
            time.sleep(0.12)
        return rows

    def reads_as(self, row: dict) -> bool:
        """Is this chat's name really what the screen shows at that spot? True when nothing can be read there."""
        from .. import ocr

        try:
            L, T, r, b, split = self.geom()
            lines = ocr.read_region(L, row["cy"] - 34, split, row["cy"] + 14, scale=2.0)
        except Exception:
            return True
        want = _norm(row["title"]).replace(" ", "")
        texts = [t for t in (_norm(x.text).replace(" ", "") for x in lines) if len(t) >= 3]
        return not texts or not want or any(
            want in t or (len(t) >= 4 and t in want) or difflib.SequenceMatcher(None, want, t).ratio() >= 0.6 for t in texts)

    def spot(self, row: dict, again: bool) -> dict | None:
        """Where to click for this chat, looked up now and not from memory. None = it cannot be pointed at safely."""
        import pyautogui

        if "visible" not in row:                      # a search result, read from the picture
            if not again:
                return row
            now = [r for r in self.parse_rows(self.ocr_left()) if same_name(r["title"], row["title"])]
            return {**row, "cx": now[0]["cx"], "cy": now[0]["cy"]} if len(now) == 1 else row
        for _ in range(3):
            top, bottom = self.list_area()
            if not top <= row["cy"] <= bottom:        # never point at the taskbar or at anything else outside the list
                return None
            pyautogui.moveTo(row["cx"], row["cy"])    # travel first, then check: the list may move meanwhile
            now = self.exact_row(row["title"])
            if now is None:
                return None
            if abs(now["cy"] - row["cy"]) <= 4 and self.reads_as(now):
                return now
            row = now
        return None

    def uncover(self, x: int, y: int) -> None:
        """Nothing may lie over the spot that is clicked next."""
        from .. import view

        dock = getattr(self.app, "dock", None)
        if dock:
            dock.clear_point(x, y)
        top = view.window_at(x, y)
        if not top or top == self.h or view._pid(top) == view._pid(self.h):
            return
        self.full_view()
        self.fg_guard()
        top = view.window_at(x, y)
        if top and top != self.h and view._pid(top) != view._pid(self.h):
            raise PolicyError(f"The window '{view.title_of(top)[:60]}' stays on top of WhatsApp and covers the chat, so it cannot be "
                              "clicked. Nothing typed. Ask the user to close that window.")

    def open_row(self, title: str) -> bool:
        """Open a chat of the chat list without the mouse, by its exact name, through Windows' accessibility tree."""
        try:
            u, U = uia.uia(), uia.U
            row = self.row_element(title)
            if not row:
                return False
            inner = row.FindAll(U.TreeScope_Descendants, u.CreateTrueCondition())
            for el in [row] + [inner.GetElement(i) for i in range(min(inner.Length, 6))]:
                pat = el.GetCurrentPattern(U.UIA_LegacyIAccessiblePatternId)
                acc = pat.QueryInterface(U.IUIAutomationLegacyIAccessiblePattern) if pat else None
                if acc and (acc.CurrentDefaultAction or "").strip():
                    acc.DoDefaultAction()
                    return True
        except Exception:
            pass
        return False

    def clear_search(self):
        import pyautogui

        self.fg_guard()
        pyautogui.press("escape")

    def find(self, query: str, ctx) -> list[dict]:
        rows = self.search(query, ctx)
        self.clear_search()
        return rows

    def ranked_matches(self, query: str, ctx) -> tuple[list[dict], list[str]]:
        """Chats for a name or short form, best first. Tries: a short form you used before, the words as said, then names
        from the people directory ('KVR' -> 'K V Rao'). Equally good matches are ordered by how much you interact:
        recent chats first (WhatsApp lists them newest first), plus how often you messaged them through RAM AI."""
        from ..people import clean_query, match as pmatch, norm as pnorm, rank

        ppl = self.app.people
        self.ensure()
        hit = self.exact_row(query)
        if hit:   # the chat is on screen under exactly this name: no search, no OCR
            return [{**hit, "section": "chats", "key": "wa:" + pnorm(hit["title"]), "score": 1.0, "why": "exact name",
                     "interactions": 8, "order": 0}], [query]
        q = clean_query(query)
        al = ppl.db.one("SELECT a.key, p.wa_title FROM aliases a JOIN people p ON p.key=a.key WHERE a.alias=? AND a.channel='whatsapp'", (q,))
        tries = ([al["wa_title"]] if al and al["wa_title"] and not truncated(al["wa_title"]) else []) + [query]
        for c in ppl.candidates(query, "whatsapp") + ppl.candidates(query, "mail"):
            nm = c.get("wa_title") or c.get("name")
            if nm and not truncated(nm) and c["score"] >= 0.8 and pnorm(nm) not in [pnorm(t) for t in tries]:
                tries.append(nm)
        for i, t in enumerate(tries[:4]):   # a name you used before, or one known for these words: on screen in the chat list?
            if t == query:
                continue                     # already checked above
            hit = self.exact_row(t)
            if hit:
                mine = bool(al) and i == 0
                why = f"you used '{q}' for this chat before" if mine else f"found as '{t}' (people you know)"
                return [{**hit, "section": "chats", "key": "wa:" + pnorm(hit["title"]), "score": 1.01 if mine else 0.8,
                         "why": why, "interactions": 8, "order": 0}], [query, t]
        rows, used = [], []
        for t in tries[:4]:
            used.append(t)
            rows = self.search(t, ctx)
            if rows:
                break
        cands = []
        for i, r in enumerate(rows):
            key = "wa:" + pnorm(r["title"])
            sc, why = pmatch(query, r["title"])
            if sc == 0 and used[-1] != query:
                sc, why = 0.8, f"found as '{used[-1]}' (people you know)"
            sc = max(sc, 0.6)
            if al and al["key"] == key:
                sc, why = 1.01, f"you used '{q}' for this chat before"
            known = ppl.db.one("SELECT messaged FROM people WHERE key=?", (key,))
            recent = max(0, 8 - i) if (r.get("section") or "chats").startswith("chats") else 0
            cands.append({**r, "key": key, "score": round(sc, 2), "why": why or "WhatsApp search",
                          "interactions": recent + 3 * (known["messaged"] if known else 0), "order": i})
        return rank(cands), used

    def reset_search(self):
        """Clear WhatsApp's search box (its x button) so the chat list is not left filtered after RAM AI used it."""
        import pyautogui

        from .. import ocr

        try:
            L, T, r, b, split = self.geom()
            xs = [x for x in ocr.read_region(L, T, split, T + 220, scale=2.0) if x.text.strip().lower() in ("x", "×")]
            if xs:
                self.fg_guard()
                pyautogui.click(xs[0].cx, xs[0].cy)
                time.sleep(0.2)
        except Exception:
            pass

    def open_chat(self, query: str, ctx, choice: int | None = None) -> str:
        import pyautogui

        from ..people import explain

        ranked, used = self.ranked_matches(query, ctx)
        self.pick_note = ""
        if not ranked:
            self.reset_search()
            raise PolicyError(f"No WhatsApp chat matches '{query}' (searched: {', '.join(used)}). Ask the user for the name as saved in WhatsApp.")
        if choice is not None:
            if not 1 <= choice <= len(ranked):
                raise PolicyError(f"choice {choice} is out of range; there are {len(ranked)} matching chats: {describe(ranked)}")
            row = ranked[choice - 1]
            self.pick_note = f"option {choice} chosen: {row['title']}"
        else:
            row = ranked[0]
            if len(ranked) > 1 or _norm(row["title"]) != _norm(query):
                self.pick_note = explain(query, ranked, lambda c: c["title"])
        hdr = None
        for attempt in range(3):  # a missed click or a slow repaint: look again where the chat is now; last, without the mouse
            self.fg_guard()
            at = self.spot(row, again=attempt > 0) if attempt < 2 else None
            if at:
                self.uncover(at["cx"], at["cy"])
                pyautogui.click(at["cx"], at["cy"])
            elif not self.open_row(row["title"]):
                continue
            hdr = uia.wait_for(lambda: self.header_ok(row["title"]), 4, 0.25)
            if hdr:
                break
        if not hdr:
            raise PolicyError(f"Tried to open '{row['title']}' three ways but cannot confirm that chat is open (WhatsApp shows '{self.header_seen()}'). "
                              "Nothing typed. Do not work around this with manual clicks; report it to the user.")
        self.reset_search()
        return row["title"]

    def composer(self):
        """The open chat's message box from Windows' accessibility tree: (element, text in it), or None if not there
        (yet). The text is None when it cannot be read."""
        try:
            u, U = uia.uia(), uia.U
            el = uia.root(self.h).FindFirst(U.TreeScope_Descendants, u.CreateAndCondition(
                u.CreatePropertyCondition(U.UIA_ControlTypePropertyId, U.UIA_EditControlTypeId),
                u.CreateNotCondition(u.CreatePropertyCondition(U.UIA_NamePropertyId, "Search or start a new chat"))))
            if not el or not re.match(r"^type a message", uia.name_of(el).strip(), re.I):
                return None
            l, t, r, b = uia.rect(el)
            if r - l < 20 or b - t < 10:
                return None
            try:
                val = el.GetCurrentPattern(U.UIA_ValuePatternId).QueryInterface(U.IUIAutomationValuePattern).CurrentValue
            except Exception:
                val = None
            return el, (None if val is None else str(val))
        except Exception:
            return None

    def focus_composer(self):
        """Click into the message box of the open chat. WhatsApp may still be drawing the chat right after it was opened,
        so this waits a few seconds for the box. A draft that RAM AI itself left there is cleared; anyone else's is not."""
        import pyautogui

        self.fg_guard()
        end = time.time() + 5
        while True:
            got = self.composer()
            if got:
                el, val = got
                if val and val.strip():
                    if not (self.typed and _clean(val) == _clean(self.typed)):
                        raise PolicyError("The message box in this chat already holds a draft that RAM AI did not type. "
                                          "Nothing typed; ask the user to send or clear that draft.")
                    l, t, r, b = uia.rect(el)
                    self.fg_guard()
                    pyautogui.click((l + r) // 2, (t + b) // 2)
                    pyautogui.hotkey("ctrl", "a")
                    pyautogui.press("delete")
                    time.sleep(0.2)
                    continue   # read it again: it must be empty now
                l, t, r, b = uia.rect(el)
                self.fg_guard()
                pyautogui.click((l + r) // 2, (t + b) // 2)
                break
            ph = [x for x in self.ocr_bottom() if "type a message" in _norm(x.text)]
            if ph:
                self.fg_guard()
                pyautogui.click(ph[0].cx, ph[0].cy)
                break
            if time.time() > end:
                raise PolicyError("The message box is not empty or not visible ('Type a message' not shown). Nothing typed; "
                                  "ask the user to clear any draft in that chat.")
            time.sleep(0.3)
        time.sleep(0.15)
        self.fg_guard()

    def compose(self, text: str, ctx):
        import pyautogui

        self.focus_composer()
        self.fg_guard()
        self.typed = text
        paste_text(text)
        self.fg_guard()
        got = read_box()
        if _clean(got) != _clean(text):
            # leave nothing half-typed behind: clear the box, then report
            self.fg_guard()
            pyautogui.hotkey("ctrl", "a")
            pyautogui.press("delete")
            raise PolicyError("After pasting, the message box differs from the intended text " + first_difference(text, got) +
                              ". The box was cleared; nothing sent. This is NOT a length limit (WhatsApp allows ~65,000 characters).")

    def send(self, chat_title: str, text: str) -> dict:
        import pyautogui

        self.fg_guard()
        if not self.header_ok(chat_title):
            raise PolicyError(f"The open chat is now '{self.header_seen()}', not '{chat_title}'. Nothing sent.")
        if _clean(read_box()) != _clean(text):
            raise PolicyError("The message box no longer holds exactly the approved text. Nothing sent.")
        self.fg_guard()
        pyautogui.press("enter")
        snippet = _norm(text)[:25]

        def done():
            empty = any("type a message" in _norm(x.text) for x in self.ocr_bottom())
            tail = self.ocr_conversation()[-6:]
            bubble = any(snippet and snippet in _norm(x.text) for x in tail)
            return {"box_empty": empty, "bubble_seen": bubble} if empty else None

        st = uia.wait_for(done, 4, 0.3) or {"box_empty": False, "bubble_seen": False}
        return st

    def read_chat(self, query: str, n: int, ctx, choice: int | None = None) -> dict:
        title = self.open_chat(query, ctx, choice)
        lines, shot = self.conversation_shot()
        msgs = classify_messages(lines, shot, n)
        return {"chat": title, "messages": msgs,
                "note": "Latest message last. from='you' = sent BY THE USER (green bubble), from='them' = sent by the other person, "
                        "'system' = date/notice. Quote who said what exactly as labelled; if from is 'unknown', say you cannot tell. A message "
                        "that starts with 'You' + a line is a REPLY quoting an earlier message of the user's; the actual sender is the 'from' label."}


# ================================================================== web backend (only if the app is not installed)
SEARCH_BOX = 'div[contenteditable="true"][data-tab="3"], div[role="textbox"][aria-label*="Search" i]'
COMPOSER = 'footer div[contenteditable="true"][role="textbox"], footer div[contenteditable="true"][data-tab="10"]'
HEADER_TITLE = "header span[title], #main header span[dir='auto']"


def _q(s: str) -> str:
    return '"' + s.replace('"', '\\"') + '"'


class Web:
    def __init__(self, app):
        self.app = app
        self.pw = self.ctx = self.page = None

    async def ensure(self):
        if self.page and not self.page.is_closed():
            return self.page
        from playwright.async_api import async_playwright

        self.pw = await async_playwright().start()
        self.ctx = await self.pw.chromium.launch_persistent_context(str(self.app.data_path / "whatsapp_profile"), channel="msedge", headless=False)
        self.page = self.ctx.pages[0] if self.ctx.pages else await self.ctx.new_page()
        await self.page.goto("https://web.whatsapp.com/", wait_until="domcontentloaded")
        return self.page

    async def require_login(self):
        p = await self.ensure()
        for _ in range(40):
            if await p.query_selector(SEARCH_BOX):
                return p
            if await p.query_selector("canvas[aria-label*='QR' i], div[data-ref]"):
                raise PolicyError("WhatsApp Web shows a QR code. Scan it yourself in the Edge window, then retry.")
            await asyncio.sleep(0.25)
        raise PolicyError("WhatsApp Web UI not recognised (changed or blocked). Complete the action manually.")

    async def titles(self, query: str):
        p = await self.require_login()
        box = await p.wait_for_selector(SEARCH_BOX, timeout=8000)
        await box.click()
        await p.keyboard.press("Control+A")
        await p.keyboard.type(query, delay=15)
        await asyncio.sleep(0.9)
        t = await p.eval_on_selector_all("#pane-side span[title]", "els => els.map(e => e.getAttribute('title'))")
        return p, [x for x in t if x]

    async def header(self):
        el = await self.page.query_selector(HEADER_TITLE)
        return (await el.get_attribute("title") or await el.inner_text()) if el else ""


# ================================================================== dispatcher
class WhatsApp:
    def __init__(self, app):
        self.app = app
        self.desktop = Desktop(app)
        self.web = Web(app)
        self.prepared: dict | None = None
        self.lock = asyncio.Lock()

    async def discard_draft(self) -> None:
        """The user declined a message that was already typed into the chat box: take it out again, so the unsent text is not
        left behind (it would block the next attempt and could be sent by accident). Best effort; only clears the box of the
        very chat it was typed in."""
        pr, self.prepared = self.prepared, None
        if not pr or pr.get("backend") != "desktop":
            return
        async with self.lock:
            def run():
                import pyautogui

                d = self.desktop
                d.h = find_wa_window() or d.h
                if not d.h:
                    return
                d.fg_guard()
                if not d.header_ok(pr["chat"]):
                    return
                for el in uia.find_all(uia.root(d.h), ctype="edit"):
                    if re.match(r"^type a message", uia.name_of(el).strip(), re.I):
                        uia.click_el(el)
                        time.sleep(0.15)
                        d.fg_guard()
                        pyautogui.hotkey("ctrl", "a")
                        pyautogui.press("delete")
                        return
            try:
                await asyncio.to_thread(run)
            except Exception:
                pass

    def healed(self, fn, ctx):
        """Run a find / read / prepare step (never a send). If it fails for a window, focus or layout reason, repair the
        window and try once more."""
        try:
            return fn()
        except PolicyError as e:
            if ctx.stopped() or not RECOVERABLE.search(str(e)):
                raise
            ctx.app.db.audit(ctx.task_id, ctx.device, "thought", None,
                             {"text": f"WhatsApp step failed: {str(e).split('. ')[0][:170]}. Fixing the window and trying once more."})
            self.desktop.heal()
            return fn()

    def backend(self) -> str:
        pref = self.app.settings.get("whatsapp_backend", "auto")
        if pref in ("desktop", "web"):
            return pref
        return "desktop" if self.app.start_apps.has("whatsapp") else "web"

    async def status(self) -> str:
        if self.backend() == "desktop":
            def f():
                try:
                    self.desktop.ensure()
                    return "ready (desktop app)"
                except PolicyError as e:
                    return f"not_ready: {e}"
            return await asyncio.to_thread(f)
        try:
            await self.web.require_login()
            return "ready (web)"
        except PolicyError as e:
            return f"not_ready: {e}"


class NoArgs(Args):
    pass


class FindArgs(Args):
    query: str = Field(max_length=120, description="Name (or part of it) as the user said it")


class ReadArgs(Args):
    contact: str = Field(max_length=120)
    choice: int | None = Field(None, ge=1, le=50, description="Only when several chats share the name: the number the user picked")
    max_messages: int = Field(15, ge=1, le=50)


class MsgArgs(Args):
    contact: str = Field(max_length=120, description="Name as the user said it")
    text: str = Field(min_length=1, max_length=4000)
    choice: int | None = Field(None, ge=1, le=50, description="Only when several chats share the name: the number the user picked from the candidates")

    @field_validator("text")
    @classmethod
    def _no_ai_signoff(cls, v: str) -> str:
        from ..signoff import strip_ai_signoff

        return strip_ai_signoff(v)


async def t_open(a, ctx):
    return {"backend": ctx.app.whatsapp.backend(), "status": await ctx.app.whatsapp.status()}


async def t_find(a: FindArgs, ctx):
    wa = ctx.app.whatsapp
    async with wa.lock:
        if wa.backend() == "desktop":
            def run():
                ranked, used = wa.desktop.ranked_matches(a.query, ctx)
                wa.desktop.reset_search()
                return ranked, used
            ranked, used = await asyncio.to_thread(wa.healed, run, ctx)
            from ..people import explain
            return {"backend": "desktop", "candidates": describe(ranked), "picked": ranked[0]["title"] if ranked else None,
                    "why": explain(a.query, ranked, lambda c: c["title"]) if ranked else f"no chat found (searched {used})",
                    "next": "whatsapp_send_message picks the first candidate automatically (best match; if tied, the chat you "
                            "interact with most). Pass choice=<number> only if the user wants another one."}
        p, titles = await wa.web.titles(a.query)
        chosen, c2 = choose(a.query, titles)
        await p.keyboard.press("Escape")
        return {"backend": "web", "candidates": [{"choice": i + 1, "title": t} for i, t in enumerate(c2)], "unique_match": chosen}


async def t_read(a: ReadArgs, ctx):
    wa = ctx.app.whatsapp
    async with wa.lock:
        if wa.backend() == "desktop":
            return await asyncio.to_thread(wa.healed, lambda: wa.desktop.read_chat(a.contact, a.max_messages, ctx, a.choice), ctx)
        p, titles = await wa.web.titles(a.contact)
        chosen, c2 = choose(a.contact, titles)
        if a.choice:
            chosen = c2[a.choice - 1] if 0 < a.choice <= len(c2) else None
        if not chosen:
            raise PolicyError(f"Ambiguous or no match: {c2[:8]}")
        await p.click(f"#pane-side span[title={_q(chosen)}]")
        await asyncio.sleep(0.6)
        rows = await p.eval_on_selector_all(
            "div.message-in, div.message-out",
            "els => els.slice(-%d).map(e => ({dir: e.classList.contains('message-out') ? 'me' : 'them', text: (e.innerText||'').slice(0,500)}))" % a.max_messages)
        return {"chat": chosen, "messages": rows}


async def t_prepare(a: MsgArgs, ctx):
    wa = ctx.app.whatsapp
    async with wa.lock:
        wa.prepared = None
        if wa.backend() == "desktop":
            def run():
                title = wa.desktop.open_chat(a.contact, ctx, a.choice)
                wa.desktop.compose(a.text, ctx)
                return title
            title = await asyncio.to_thread(wa.healed, run, ctx)
            wa.prepared = {"contact": a.contact, "text": a.text, "choice": a.choice, "chat": title, "backend": "desktop",
                           "why": getattr(wa.desktop, "pick_note", "")}
        else:
            p, titles = await wa.web.titles(a.contact)
            chosen, c2 = choose(a.contact, titles)
            if a.choice:
                chosen = c2[a.choice - 1] if 0 < a.choice <= len(c2) else None
            if not chosen:
                raise PolicyError(f"AMBIGUOUS or no match for '{a.contact}'. Candidates: {c2[:8]}. Ask the user, then pass choice.")
            await p.click(f"#pane-side span[title={_q(chosen)}]")
            box = await p.wait_for_selector(COMPOSER, timeout=8000)
            await box.click()
            await p.keyboard.press("Control+A")
            await p.keyboard.press("Delete")
            await p.keyboard.insert_text(a.text)
            title = await wa.web.header()
            if not same_name(title, chosen):
                raise PolicyError(f"Opened chat '{title}', expected '{chosen}'. Nothing sent.")
            wa.prepared = {"contact": a.contact, "text": a.text, "choice": a.choice, "chat": title, "backend": "web"}
        return {"prepared_for": title, "text": a.text, "verified": "chat header matches and the message box holds exactly this text",
                "note": "NOT sent. Call whatsapp_send_prepared with the same contact, text and choice; the user will be asked to approve."}


def _same_prep(pr, a: MsgArgs) -> bool:
    return bool(pr) and pr["contact"] == a.contact and pr["text"] == a.text and pr.get("choice") == a.choice


async def send_preview(a: MsgArgs, ctx):
    pr = ctx.app.whatsapp.prepared
    if not _same_prep(pr, a):
        raise PolicyError("Prepare this exact message first with whatsapp_prepare_message")
    why = f"\nPicked: {pr['why']}" if pr.get("why") else ""
    return {"text": f"SEND WHATSAPP MESSAGE\nTo chat: {pr['chat']}  (you asked for: {a.contact}"
                    f"{', option ' + str(a.choice) if a.choice else ''}){why}\n--- message ---\n{a.text}",
            "digest": hashlib.sha256((a.contact + "\0" + a.text + "\0" + str(a.choice)).encode()).hexdigest()}


async def t_send(a: MsgArgs, ctx):
    wa = ctx.app.whatsapp
    key = "wa:" + hashlib.sha256((a.contact + "\0" + a.text + "\0" + ctx.task_id).encode()).hexdigest()
    if ctx.app.db.one("SELECT 1 FROM sent WHERE key=?", (key,)):
        raise PolicyError("Already sent in this task; not sending again.")
    async with wa.lock:
        pr = wa.prepared
        if not _same_prep(pr, a):
            raise PolicyError("Prepared message does not match the approved one. Nothing sent.")
        if pr["backend"] == "desktop":
            def run():
                # verification happens inside send() before Enter; mark the ledger right before pressing Enter
                ctx.app.db.exec("INSERT INTO sent(key,ts) VALUES(?,strftime('%s','now'))", (key,))
                try:
                    return wa.desktop.send(pr["chat"], a.text)
                except PolicyError:
                    ctx.app.db.exec("DELETE FROM sent WHERE key=?", (key,))  # refused before Enter: nothing was sent
                    raise
            st = await asyncio.to_thread(run)
            wa.prepared = None
            if st["box_empty"]:
                try:
                    from ..people import norm as pnorm
                    ctx.app.people.note(wa_title=pr["chat"], source="whatsapp", sent="whatsapp")
                    ctx.app.people.learn(a.contact, "whatsapp", "wa:" + pnorm(pr["chat"]))
                except Exception:
                    pass
            if st["box_empty"] and st["bubble_seen"]:
                return {"sent_verified": True, "chat": pr["chat"], "evidence": "message box emptied and the new bubble shows the text"}
            if st["box_empty"]:
                return {"sent": True, "chat": pr["chat"], "evidence": "message box emptied after Enter; bubble text not confirmed by OCR"}
            return {"sent": "uncertain", "warning": "Enter pressed but the box did not empty. Do NOT resend; ask the user to check the chat."}
        page = wa.web.page
        title = await wa.web.header()
        if not same_name(title, pr["chat"]):
            raise PolicyError(f"Open chat is '{title}', not '{pr['chat']}'. Nothing sent.")
        ctx.app.db.exec("INSERT INTO sent(key,ts) VALUES(?,strftime('%s','now'))", (key,))
        before = await page.eval_on_selector_all("div.message-out", "els => els.length")
        await page.keyboard.press("Enter")
        await asyncio.sleep(1.5)
        after = await page.eval_on_selector_all("div.message-out", "els => els.slice(-1).map(e => (e.innerText||''))")
        count = await page.eval_on_selector_all("div.message-out", "els => els.length")
        wa.prepared = None
        if count > before and after and a.text.strip()[:40] in after[0]:
            return {"sent_verified": True, "chat": title}
        return {"sent": "uncertain", "warning": "Could not verify. Do NOT resend; ask the user to check the chat."}


class ExtractArgs(Args):
    source: str = Field(max_length=120, description="Chat that receives the lists, e.g. a broadcast or group name")
    marker: str = Field(min_length=3, max_length=80, description="Text that identifies the list, e.g. 'LME (Rates In $/MT)'")
    line_start: str = Field(min_length=2, max_length=40, description="First word of the wanted line, e.g. 'Copper'")
    contact: str = Field(max_length=120, description="Chat to send the line and its timestamp to")
    include_time: bool = True
    time_format: Literal["list_stamp", "received"] = Field(
        "list_stamp", description="Second line: 'list_stamp' = the timestamp printed inside the list; 'received' = 'Received HH:MM, DD Mon' (when WhatsApp received it)")


def compose_relay(info: dict, include_time: bool, time_format: str) -> str:
    """The exact text to send; refuses rather than guessing a missing time."""
    if not include_time:
        return info["line"]
    if time_format == "received":
        if not info.get("received") or not info.get("day"):
            raise PolicyError(f"Nothing sent: the received time of '{info['line']}' could not be read.")
        return f"{info['line']}\nReceived {info['received']}, {info['day']}"
    if not info.get("stamp"):
        raise PolicyError(f"Nothing sent: the timestamp of '{info['line']}' could not be read.")
    return f"{info['line']}\n{info['stamp']}"


async def extract_preview(a: ExtractArgs, ctx):
    wa = ctx.app.whatsapp
    if wa.backend() != "desktop":
        raise PolicyError("This routine needs the WhatsApp desktop app")
    async with wa.lock:
        need = "received" if a.include_time and a.time_format == "received" else "stamp"
        info = await asyncio.to_thread(wa.healed, lambda: wa.desktop.extract(a.source, a.marker, a.line_start, ctx, need), ctx)
    if not info.get("found"):
        raise PolicyError(f"Nothing sent: {info.get('reason')} in '{info.get('chat', a.source)}'.")
    text = compose_relay(info, a.include_time, a.time_format)
    msg = MsgArgs(contact=a.contact, text=text)
    await t_prepare(msg, ctx)
    ctx.scratch["extract"] = msg
    pv = await send_preview(msg, ctx)
    return {"text": pv["text"] + f"\n(read from the chat '{info['chat']}')", "digest": pv["digest"]}


async def t_send_extract(a: ExtractArgs, ctx):
    msg = ctx.scratch.pop("extract", None)
    if msg is None:
        raise PolicyError("Nothing was prepared; nothing sent.")
    return {**await t_send(msg, ctx), "text": msg.text}


async def quick_preview(a: MsgArgs, ctx):
    await t_prepare(a, ctx)  # opens the chat, verifies the header, types and verifies the text (nothing sent)
    return await send_preview(a, ctx)


def register(reg: Registry) -> None:
    R = Risk
    reg.register(Tool("whatsapp_send_message", "FASTEST way to send a WhatsApp message (also called a message/msg) in ONE call. contact may be a NAME or SHORT FORM (KVR, Suresh, Srini): the best-matching chat is picked (if several match equally, the one you interact with most) and shown on the approval card. Finds and verifies the chat, types the text, gets approval, sends. Use choice=<number> only if the user wants a different match.", MsgArgs, t_send, R.HIGH, 120, preview=quick_preview, reversible=False))
    reg.register(Tool("whatsapp_send_extract", "Reliable ONE-call routine for relaying a price list: in chat `source` take the newest message containing `marker`, copy its line starting `line_start` plus its timestamp, and send those two lines to `contact`. ALWAYS use this for 'copper rate' style requests instead of reading and scrolling yourself.", ExtractArgs, t_send_extract, R.HIGH, 120, preview=extract_preview, reversible=False))
    reg.register(Tool("whatsapp_open", "Open WhatsApp (desktop app if installed, else web) and report readiness.", NoArgs, t_open, R.LOW, 60))
    reg.register(Tool("whatsapp_find_chat", "Search WhatsApp by name or short form; lists every matching chat best first (identical names listed separately) and which one would be picked.", FindArgs, t_find, R.READ, 60, untrusted=True))
    reg.register(Tool("whatsapp_read_chat", "Read the visible latest messages of a chat found by name.", ReadArgs, t_read, R.READ, 60, untrusted=True))
    reg.register(Tool("whatsapp_prepare_message", "Open the chat by name, verify it, and type the message WITHOUT sending. If it says AMBIGUOUS, ask the user and retry with choice.", MsgArgs, t_prepare, R.LOW, 90))
    reg.register(Tool("whatsapp_send_prepared", "Send the prepared message (same contact/text/choice). User sees recipient and exact text and must approve.", MsgArgs, t_send, R.HIGH, 60, preview=send_preview, reversible=False))
