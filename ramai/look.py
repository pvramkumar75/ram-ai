"""See the result of an action at once.

Before, each click cost the model four rounds: click, wait a fixed 5 s, read the screen, think. Now the action itself watches the
window, notices when it has changed and come to rest, and hands back what is on it - so the next decision starts right away.
Everything here only looks (pixels and Windows' own text reader, on this PC); it never clicks or types."""
from __future__ import annotations

import ctypes
import re
import time
from ctypes import wintypes

from . import uia

GRID = (96, 54)
MOVED = 0.003        # share of the window that must differ before it counts as "something happened"
STILL = 0.010        # less than this between two looks = at rest (a blinking caret or a small spinner is not movement)
MARK = "\n[SCREEN NOW]\n"          # what the screen showed after an action; only the newest ones are kept in the history
MAX_LINES, MAX_CHARS = 160, 6000

#        (longest wait for a first change, longest in all, how long it must rest)
PACE = {"click": (0.9, 6.0, 0.30), "click_text": (0.9, 6.0, 0.30), "ui_click": (0.9, 6.0, 0.30), "hotkey": (0.6, 5.0, 0.25),
        "type_text": (0.3, 1.5, 0.20), "ui_type": (0.3, 1.5, 0.20), "scroll": (0.4, 1.5, 0.15), "open_url": (5.0, 10.0, 0.50),
        "launch_app": (1.0, 8.0, 0.50), "focus_window": (0.3, 1.5, 0.15), "screenshot": (0.0, 0.0, 0.0), "wait": (0.0, 0.0, 0.0)}
PRIVATE = ("whatsapp", "outlook", "teams", "telegram", "slack", "signal", "messenger", "discord", "skype", "message (")


LOADING = re.compile(r"^\W*(loading|please wait|just a moment|processing|one moment|fetching|getting things ready)\b", re.I)


def _ours(h: int) -> bool:
    return bool(h) and uia.is_ramai_window(h)


def window_at(x: int, y: int) -> int:
    u = uia.user32
    u.WindowFromPoint.restype, u.WindowFromPoint.argtypes = ctypes.c_void_p, [wintypes.POINT]
    u.GetAncestor.restype, u.GetAncestor.argtypes = ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_uint]
    return u.GetAncestor(u.WindowFromPoint(wintypes.POINT(int(x), int(y))) or 0, 2) or 0


def work_window(ctx) -> int:
    """The window the agent is working in, without changing what is in front."""
    h = uia.user32.GetForegroundWindow()
    tr = getattr(ctx.app, "work", None)
    if (not h or _ours(h)) and tr is not None:
        h = tr.current() or h
    return h or 0


def not_ours(lines: list) -> list:
    """Drop text that belongs to RAM AI's own small window lying over the app: it must never be read as, or clicked in, the app."""
    seen: dict[int, bool] = {}
    out = []
    for ln in lines:
        h = window_at(ln.cx, ln.cy)
        if h not in seen:
            seen[h] = _ours(h)
        if not seen[h]:
            out.append(ln)
    return out


def picture(ctx):
    """A tiny grey picture of the work window: cheap to take (about 40 ms) and enough to see whether anything moved."""
    import mss
    from PIL import Image

    h = work_window(ctx)
    if not h or uia.user32.IsIconic(h):
        return None
    r = wintypes.RECT()
    uia.user32.GetWindowRect(h, ctypes.byref(r))
    l, t, w, b = max(r.left, 0), max(r.top, 0), r.right, r.bottom
    if w - l < 40 or b - t < 40:
        return None
    with mss.mss() as s:
        shot = s.grab({"left": l, "top": t, "width": w - l, "height": b - t})
    img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    for x1, y1, x2, y2 in uia.ramai_window_rects():          # its own window shows a running clock: not the app's doing
        if _ours(window_at((x1 + x2) // 2, (y1 + y2) // 2)):
            img.paste((0, 0, 0), (x1 - l, y1 - t, x2 - l, y2 - t))
    return (h, l, t, w, b), img.resize(GRID, Image.BOX).convert("L").tobytes()


def differ(a, b) -> float:
    """Share of the window that looks different, 0 to 1. Another window, or a moved one, counts as all of it."""
    if a is None or b is None or a[0] != b[0]:
        return 0.0 if a is b else 1.0
    return sum(abs(x - y) > 10 for x, y in zip(a[1], b[1])) / len(a[1])


def settle(ctx, before, first: float, most: float, calm: float, tick: float = 0.06) -> bool:
    """Wait until the window has changed and come to rest. True if it changed compared with `before`."""
    t0 = rest = time.monotonic()
    last = picture(ctx)
    moved = differ(before, last) > MOVED
    while not ctx.stopped():
        now = time.monotonic()
        if now - t0 >= most or (moved and now - rest >= calm) or (not moved and now - t0 >= first):
            break
        time.sleep(tick)
        cur = picture(ctx)
        if differ(last, cur) > STILL:
            rest = time.monotonic()
        moved = moved or differ(before, cur) > MOVED
        last = cur
    ctx.scratch["seen"] = last
    return moved


def text_lines(ctx, scale: float = 1.5):
    from . import ocr

    h = work_window(ctx)
    l, t, r, b = uia.rect(uia.root(h))
    lines = ocr.read_region(max(l, 0), max(t, 0), r, b, scale=scale)
    return h, t, sorted(not_ours(lines), key=lambda x: (x.y // 12, x.x))


def allowed(ctx) -> bool:
    """Only where the model would have looked anyway: never excluded apps, and not chats or mail, which have their own tools."""
    from .tools.computer import is_excluded

    title = uia.window_title(work_window(ctx)).lower()
    return not is_excluded(ctx.app) and not any(p in title for p in PRIVATE)


def points_valid(ctx) -> bool:
    """Centres from the text reader can be clicked directly when the window is on the main screen."""
    import mss

    with mss.mss() as s:
        m = s.monitors[1]
    r = wintypes.RECT()
    uia.user32.GetWindowRect(work_window(ctx), ctypes.byref(r))
    if m["left"] or m["top"] or not (0 <= (r.left + r.right) // 2 < m["width"]):
        return False
    ctx.app.screen_state = {"monitor": 1, "left": 0, "top": 0, "width": m["width"], "height": m["height"], "time": time.time()}
    return True


def read(ctx, until: float = 0.0) -> dict | None:
    """What is on the work window now, as 'text @x,y' lines. until: a web page may stay nearly empty until this moment."""
    if not allowed(ctx):
        return None
    while True:
        h, top, lines = text_lines(ctx)
        title = uia.window_title(h)
        page = [x for x in lines if x.y > top + 130]
        blank = len(page) < 4 and uia.is_browser_title(title)
        busy = len(lines) < 12 and any(LOADING.search(x.text) for x in lines)
        if not (blank or busy) or time.monotonic() >= until or ctx.stopped():
            break
        time.sleep(0.25)
    out, size = [], 0
    for x in lines[:MAX_LINES]:
        s = f"{x.text[:160]} @{x.cx},{x.cy}"
        size += len(s)
        if size > MAX_CHARS:
            break
        out.append(s)
    res = {"window": title, "lines": out}
    if len(out) < len(lines):
        res["more"] = f"{len(lines) - len(out)} more lines: read_screen_text(contains=...)"
    if points_valid(ctx):
        res["click"] = "click(x, y) works with these points"
    return res


def after(ctx, name: str, before, want_text: bool) -> tuple[dict | None, dict]:
    """Called when an action has run. Returns (what the screen shows or None, timings for the history)."""
    first, most, calm = PACE[name]
    t0 = time.monotonic()
    moved = settle(ctx, before, first, most, calm) if most else None
    info = {"settle_ms": int((time.monotonic() - t0) * 1000)}
    if moved is not None:
        info["changed"] = moved
    scr = None
    if want_text:
        scr = read(ctx, until=t0 + (8.0 if name in ("open_url", "launch_app") else 4.0))
        if scr is not None and moved is False:
            scr["note"] = "Nothing on the screen has changed since this action (yet)."
    info["look_ms"] = int((time.monotonic() - t0) * 1000)
    return scr, info


def wait(ctx, seconds: float, until_text: str | None = None) -> dict:
    """Wait for the app, not for the clock: ends as soon as the awaited text is there, or the window has changed and is at rest."""
    from . import ocr

    t0 = time.monotonic()
    end = t0 + seconds
    if until_text:
        while not ctx.stopped():
            if ocr.find_text(text_lines(ctx)[2], until_text):
                return {"waited": round(time.monotonic() - t0, 1), "appeared": until_text}
            if time.monotonic() >= end:
                return {"waited": seconds, "appeared": None, "note": f"'{until_text}' did not appear in {seconds:g} s."}
            time.sleep(0.3)
    moved = settle(ctx, ctx.scratch.get("seen") or picture(ctx), seconds, seconds, 0.6)
    return {"waited": round(time.monotonic() - t0, 1), "changed": moved}


def drop_old(messages: list[dict], keep: int = 2) -> None:
    """Old screens only mislead and slow every later step: keep the newest ones."""
    have = [m for m in messages if m.get("role") == "tool" and MARK in (m.get("content") or "")]
    for m in have[:-keep]:
        m["content"] = m["content"][:m["content"].index(MARK)] + "\n[the screen shown here has been replaced by a newer one]"
