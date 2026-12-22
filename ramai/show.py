"""Let the user watch the work, step by step, as if they were doing it themselves (setting show_work).

Many tools get their result without showing anything: mail is read straight from Outlook's store, an app is started by its
ID. With show_work on, the same tools also do it visibly: the mouse travels to the app's taskbar button and clicks it,
Outlook comes to the front, the search appears in Outlook's own search box and each mail is opened on the screen.

The result never depends on the showing: if a step cannot be shown, the work goes on without it. Scheduled runs are not
shown (nobody asked to watch them, and you may be working in another window)."""
from __future__ import annotations

import ctypes
import re
import time

from . import uia

MAILS = {"outlook_list_messages", "outlook_search", "outlook_read_many", "outlook_read"}      # shown in Outlook's window
OPENERS = {"launch_app", "open_url", "focus_window"}       # what they opened stays in front when the task ends
CAPTION = {"web_search": "Searching the web", "web_fetch": "Reading a web page", "search_files": "Looking for files", "list_folder": "Looking in a folder",
           "read_file": "Reading a file", "read_sheet": "Reading a sheet", "create_workbook": "Making the Excel file",
           "create_document": "Writing the document", "edit_workbook": "Changing the Excel file", "run_python": "Calculating"}
LINGER = 1.2              # seconds an opened mail stays in view at least
FIRST_MAILS = 5           # where a mail need not be opened to be read, only the first few of a batch are shown

RULES = """

THE USER IS WATCHING THE SCREEN and wants to see every step as a person would do it:
- launch_app, open_url, outlook_list_messages, outlook_search, outlook_read_many and outlook_read show themselves: the mouse
  goes to the app and opens it, Outlook shows the folder or the search, each mail opens on the screen. Just call them, in the
  order the user named the steps; never take screenshots or click around to 'show' something.
- 'Open Outlook and check my latest mails' = launch_app('Outlook'), then outlook_list_messages(since='today'; if empty, 'yesterday'),
  then outlook_read_many with the newest ones (about 5, unless the user said how many).
- 'Open the latest mail' = outlook_read_many(ids=[only that id]): a single mail stays open on the screen.
- 'Open ChatGPT' (or any app) = launch_app(name), nothing more: it stays open in front of the user.
"""


def on(ctx) -> bool:
    try:
        return bool(ctx.app.settings.get("show_work", True)) and not getattr(ctx, "schedule", None)
    except Exception:
        return False


def caption(ctx, name: str) -> None:
    """Work that has no window of its own: say at the pointer what is going on."""
    if name in CAPTION and on(ctx):
        try:
            ctx.app.pointer.say(CAPTION[name])
        except Exception:
            pass


# ------------------------------------------------------------------ opening an app with the mouse
def taskbar_button(app_id: str):
    """(element, how many windows it has open) of the app's button on the taskbar, or (None, 0)."""
    bar = uia.user32.FindWindowW("Shell_TrayWnd", None)
    if not bar or not app_id:
        return None, 0
    for b in uia.find_all(uia.root(bar), None, "button"):
        try:
            if b.CurrentAutomationId.lower() != f"appid: {app_id}".lower():
                continue
            l, t, r, bt = uia.rect(b)
            if r - l < 8 or bt - t < 8 or t >= uia.user32.GetSystemMetrics(1) - 4:
                return None, 0                  # the taskbar hides itself
            m = re.search(r" - (\d+) running window", uia.name_of(b))
            return b, int(m.group(1)) if m else 0
        except Exception:
            continue
    return None, 0


def _in_front(h: int) -> bool:
    return uia.user32.GetForegroundWindow() == h


def open_app(ctx, name: str, app_id: str, h: int | None = None) -> bool:
    """Open the app with the mouse, the way a person does. h: its window, when it is already running.
    True when it was really clicked; False: the caller opens it directly."""
    try:
        if not on(ctx) or ctx.stopped() or (h and _in_front(h)):
            return False
        label = f"Opening {name}"
        b, n = taskbar_button(app_id)
        if b is not None:
            x, y = uia.center(b)
            if n > 1 or (h and n == 0):         # a click would only open the list of its windows
                ctx.app.pointer.glide(x, y, label)
                ctx.app.pointer.tap()
                return False
            _press(ctx, x, y, label)
            return True
        return False if h else _from_start_menu(ctx, name, label)
    except Exception:
        return False


def _press(ctx, x: int, y: int, label: str, double: bool = False) -> None:
    from .tools.computer import _stop_check

    dock = getattr(ctx.app, "dock", None)
    if dock:
        dock.clear_point(x, y)
    ctx.app.pointer.press(x, y, double, label=label, before=lambda: _stop_check(ctx))


def _from_start_menu(ctx, name: str, label: str) -> bool:
    """Start button, type the name, click the result."""
    import pyautogui

    from .tools.computer import type_unicode

    bar = uia.user32.FindWindowW("Shell_TrayWnd", None)
    start = next((b for b in uia.find_all(uia.root(bar), None, "button") if b.CurrentAutomationId == "StartButton"), None) if bar else None
    if start is None:
        return False
    _press(ctx, *uia.center(start), label)
    shell = "Windows.UI.Core.CoreWindow"
    if not uia.wait_for(lambda: uia.classname(uia.user32.GetForegroundWindow()) == shell, 1.5, 0.05):
        return False
    type_unicode(name, ctx, 0.03)
    want = name.lower()

    def hit():
        front = uia.user32.GetForegroundWindow()
        if uia.classname(front) != shell:
            return None
        return next((e for e in uia.find_all(uia.root(front), None, "listitem")
                     if re.match(re.escape(want) + r"\b.*\bapp\b", uia.name_of(e).lower()) and uia.rect(e)[2] > uia.rect(e)[0]), None)

    e = uia.wait_for(hit, 2.5, 0.15)
    if e is None:
        if uia.classname(uia.user32.GetForegroundWindow()) == shell:      # close it again; the app is started directly
            pyautogui.press("esc")
        return False
    _press(ctx, *uia.center(e), label)
    return True


def point_at_browser(ctx, url: str) -> None:
    """A web page: the mouse goes to the browser's button first, then the page opens."""
    try:
        if on(ctx):
            b, _n = taskbar_button("MSEdge")
            if b is not None:
                host = re.sub(r"^https?://(www\.)?([^/?#]+).*$", r"\2", url)
                ctx.app.pointer.glide(*uia.center(b), f"Opening {host}")
                ctx.app.pointer.tap()
    except Exception:
        pass


# ------------------------------------------------------------------ mail, in Outlook's own window
MAIN_TITLE = re.compile(r" - Outlook$")


def outlook_main() -> int | None:
    """Outlook's main window (a mail's own window has another title)."""
    return next((h for h, t in uia.windows() if MAIN_TITLE.search(t) and uia.classname(h) == "rctrl_renwnd32"), None)


def _child(h: int, cls: str) -> int | None:
    found: list[int] = []
    proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def each(c, _):
        if uia.classname(c).lower() == cls.lower() and uia.user32.IsWindowVisible(ctypes.c_void_p(c)):
            found.append(c)
            return False
        return True

    uia.user32.EnumChildWindows(ctypes.c_void_p(h), proc(each), None)
    return found[0] if found else None


def squeeze(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip().lower()


def mail(ctx, keep: bool = False):
    """The viewer for one mail tool call, or None when nothing is to be shown (switched off, or another task has the screen)."""
    p = getattr(ctx.app, "pointer", None)
    if not (on(ctx) and ctx.scratch.get("screen") and p) or p.you_are_busy():          # your hand is on the mouse: it is only read
        return None
    return Mail(ctx, keep)


class Mail:
    """Shows in Outlook what the mail tools read. keep: the mail stays open afterwards (the user asked for just this one)."""

    def __init__(self, ctx, keep: bool = False):
        self.ctx, self.keep, self.shown, self.at = ctx, keep, 0, 0.0

    def _try(self, fn, *a):
        try:
            if not self.ctx.stopped():
                return fn(*a)
        except Exception:
            pass
        return None

    def front(self) -> int | None:
        """Outlook open, in front and not covered."""
        from .tools.apps import _unblock, launch

        h = outlook_main()
        if not h or not _in_front(h):
            launch(self.ctx.app, "Outlook", wait=20.0, ctx=self.ctx)
            h = uia.wait_for(outlook_main, 20.0, 0.2)
            if h:
                uia.focus_window(h)
        if h:
            _unblock(h, self.ctx)
        return h

    def open(self) -> bool:
        return bool(self._try(self.front))

    def folder(self, search: str = "", sent: bool = False, label: str = "") -> None:
        """The Inbox (or Sent Items) with the newest mail, or a search typed into Outlook's own search box."""
        self._try(self._folder, search, sent, label)

    def _folder(self, search: str, sent: bool, label: str) -> None:
        from .tools.outlook_com import com

        h = outlook_main()
        if not h:
            return
        point = self.ctx.app.pointer
        with com() as ol:
            exp, box = ol.ActiveExplorer(), ol.GetNamespace("MAPI").GetDefaultFolder(5 if sent else 6)
            if exp is None:
                return
            if exp.CurrentFolder.EntryID != box.EntryID:
                name = box.Name
                item = next((e for e in uia.find_all(uia.root(h), None, "treeitem") if squeeze(uia.name_of(e)).startswith(squeeze(name))), None)
                if item is not None:
                    point.glide(*uia.center(item), name)
                    point.tap()
                exp.CurrentFolder = box
            else:
                exp.ClearSearch()
            if search:
                e = next((x for x in uia.find_all(uia.root(h), None, "edit") if "search" in squeeze(uia.name_of(x)) and uia.rect(x)[2] > uia.rect(x)[0]), None)
                if e is not None:
                    point.glide(*uia.center(e), label or f"Searching: {search}")
                    point.tap()
                exp.Search(search, 1)                          # this folder and the ones below it
                return
        self._at_list(label or "Newest mails")

    def _at_list(self, label: str) -> None:
        h = outlook_main()
        grid = _child(h, "SuperGrid") if h else None
        if grid:
            l, t, r, b = uia.rect(uia.root(grid))
            self.ctx.app.pointer.glide((l + r) // 2, t + min(110, (b - t) // 3), label)

    def point(self, subject: str) -> None:
        """Before a mail opens: to its line in the list, as far as it is in view."""
        self._try(self._point, subject)

    def _point(self, subject: str) -> None:
        h = outlook_main()
        grid = _child(h, "SuperGrid") if h else None
        if not grid:
            return
        want, label = squeeze(subject)[:80], f"Opening: {subject or 'mail'}"
        l, t, r, b = uia.rect(uia.root(grid))
        for kind in ("dataitem", "listitem"):
            for e in uia.find_all(uia.root(grid), None, kind):
                x, y = uia.center(e)
                if want and want in squeeze(uia.name_of(e)) and t <= y < b and l <= x < r:
                    self.ctx.app.pointer.glide(x, y, label)
                    self.ctx.app.pointer.tap()
                    return
        self.ctx.app.pointer.say(label)

    def opened(self, h: int | None) -> None:
        """The mail's window is there: bring it to the front."""
        self.shown, self.at = self.shown + 1, time.monotonic()
        if h:
            self._try(uia.focus_window, h)

    def close(self, insp) -> None:
        """Done with this mail: leave it in view for a moment, then close it - unless it is the one the user asked for."""
        if self.keep or insp is None:
            return
        while time.monotonic() - self.at < LINGER and not self.ctx.stopped():
            time.sleep(0.05)
        insp.Close(1)             # olDiscard: nothing is changed or saved in the message
