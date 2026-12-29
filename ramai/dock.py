"""While a task runs, the work stays in view and RAM AI gets out of its way. Three layouts (setting work_view):

- "hide" (default): the RAM AI window is minimised, so only the window of the task is on the screen. It comes back as the
  small window when an approval or question needs you (and goes away again once it is answered), and when you call it.
- "mini": RAM AI shrinks to a small window that stays on top and can be dragged anywhere. It shows what the
  agent is doing, approvals, Talk, Pause and Stop; clicking it opens the full window. The apps keep their own size.
- "side": RAM AI docks on the right edge (on top), the apps the agent works in are kept on the left.

Only while a task runs; the window gets its old size and place back afterwards. dock_while_working=False turns both off."""
from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes

u32 = ctypes.windll.user32
HWND_TOPMOST, HWND_NOTOPMOST = -1, -2
SWP_NOACTIVATE, SWP_NOZORDER, SWP_SHOWWINDOW, SWP_NOMOVE, SWP_NOSIZE = 0x0010, 0x0004, 0x0040, 0x0002, 0x0001
SW_RESTORE, SW_MAXIMIZE, SW_SHOWMINNOACTIVE = 9, 3, 7
GWL_STYLE, GWL_EXSTYLE = -16, -20
WS_CAPTION, WS_EX_TOOLWINDOW, WS_EX_TOPMOST = 0x00C00000, 0x00000080, 0x00000008

u32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
u32.MonitorFromWindow.restype = wintypes.HANDLE
u32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
u32.GetWindowLongW.restype = ctypes.c_long


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


def _rect(h) -> tuple[int, int, int, int]:
    r = wintypes.RECT()
    u32.GetWindowRect(h, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def work_area(h) -> tuple[int, int, int, int]:
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    u32.GetMonitorInfoW(u32.MonitorFromWindow(h, 2), ctypes.byref(mi))
    r = mi.rcWork
    return r.left, r.top, r.right, r.bottom


MINI_W, MINI_H, MINI_TALL = 400, 210, 350   # the small window, in 96-dpi pixels (TALL: while an approval waits)


def dpi_scale(h) -> float:
    try:
        return max(1.0, u32.GetDpiForWindow(h) / 96)
    except Exception:
        return 1.0


def mini_rect(pos, size: tuple[int, int], area: tuple[int, int, int, int], margin: int = 16) -> tuple[int, int, int, int]:
    """(x, y, w, h) of the small window: where the user last left it (pos = top-left), else the bottom-right corner of
    the work area. Always kept fully on screen."""
    al, at, ar, ab = area
    w, h = min(size[0], ar - al), min(size[1], ab - at)
    x, y = (pos[0], pos[1]) if pos and len(pos) == 2 else (ar - w - margin, ab - h - margin)
    return max(al, min(int(x), ar - w)), max(at, min(int(y), ab - h)), w, h


def dock_width(screen_w: int) -> int:
    return max(440, min(640, round(screen_w * 0.30)))


def plan(win: tuple[int, int, int, int], area: tuple[int, int, int, int], dock_left: int, maximized: bool) -> tuple | None:
    """Where a work window should go so it does not sit under the docked RAM AI panel (None = leave it)."""
    l, t, r, b = win
    al, at, ar, ab = area
    if r <= dock_left + 8:
        return None
    left_w = dock_left - al
    if maximized or (r - l) > left_w * 0.85:          # big window: fill the left area
        return al, at, left_w, ab - at
    x = max(al, dock_left - (r - l))                  # small window/dialog: just slide it left
    return x, t, r - l, b - t


class Dock:
    def __init__(self, app=None):
        self.app = app
        self.users = 0
        self.ramai = None
        self.saved = None            # (rect, was_maximized, was_minimised) of the RAM AI window before the task
        self.area = None
        self.dock_left = None
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.Lock()
        self.full: set[int] = set()        # work windows that need the whole screen: never squeezed to the left
        self.minimized: list[int] = []     # windows moved out of the way; restored when the last task ends
        self.view = None                   # while a task runs: "hidden", "mini", "full" (the user opened it) or "side"
        self.tall = False                  # the small window is taller while an approval waits
        self.hide_after = False            # the small window came back for an approval: minimise it again once that is answered

    def enabled(self) -> bool:
        try:
            return bool(self.app.settings.get("dock_while_working", True))
        except Exception:
            return True

    def mode(self) -> str:
        if not self.enabled():
            return "off"
        try:
            m = self.app.settings.get("work_view", "mini")
        except Exception:
            m = "mini"
        return m if m in ("hide", "mini", "side") else "hide"

    def _find_ramai(self, minimised_too: bool = False):
        from . import uia

        wins = [h for h, t in uia.windows()
                if uia.is_ramai_window(h) and uia.classname(h) != "TkTopLevel" and u32.IsWindowVisible(h)]
        for h in wins:                    # an open window first; a minimised one only if none is open
            if not u32.IsIconic(h):
                return h
        return wins[0] if wins and minimised_too else None

    # ------------------------------------------------------------ the small window
    def _place_mini(self) -> None:
        h = self.ramai
        if not h or not u32.IsWindow(h):
            return
        if u32.IsIconic(h) or u32.IsZoomed(h):
            u32.ShowWindow(h, SW_RESTORE)
        s = dpi_scale(h)
        size = (round(MINI_W * s), round((MINI_TALL if self.tall else MINI_H) * s))
        pos = None
        if self.view == "mini":                         # already small: keep it where the user dragged it
            l, t, r, b = _rect(h)
            al, at, ar, ab = self.area
            pos = (l, b - size[1]) if (t + b) / 2 > (at + ab) / 2 else (l, t)   # lower half: grow upwards
        else:
            try:
                pos = self.app.settings.get("mini_pos") or None
            except Exception:
                pos = None
        x, y, w, hh = mini_rect(pos, size, self.area)
        u32.SetWindowPos(h, HWND_TOPMOST, x, y, w, hh, SWP_NOACTIVATE | SWP_SHOWWINDOW)
        self.view = "mini"

    def _remember_mini(self) -> None:
        h = self.ramai
        if self.view == "mini" and h and u32.IsWindow(h) and not u32.IsIconic(h):
            l, t, r, b = _rect(h)
            try:
                self.app.settings.set("mini_pos", [l, t])
            except Exception:
                pass

    def shrink(self) -> bool:
        """Back to the small window (only while a task runs)."""
        with self._lock:
            if not self.users or not self.ramai or self.mode() == "off":
                return False
            self._place_mini()
            return True

    def expand(self) -> bool:
        """The user clicked the small window: the full window again, at its old size, until they shrink it or the task ends."""
        with self._lock:
            h = self.ramai
            if not h or not u32.IsWindow(h) or self.view not in ("mini", "hidden"):
                return False
            self._remember_mini()
            self.hide_after = False
            (l, t, r, b), was_max = self.saved[0], self.saved[1]
            if u32.IsIconic(h):
                u32.ShowWindow(h, SW_RESTORE)
            u32.SetWindowPos(h, HWND_NOTOPMOST, l, t, r - l, b - t, SWP_SHOWWINDOW)
            if was_max:
                u32.ShowWindow(h, SW_MAXIMIZE)
            from . import uia

            try:                                         # in front of the app the agent works in
                u32.SetWindowPos(h, 0, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)   # HWND_TOP
                u32.BringWindowToTop(h)
                uia.focus_window(h)
            except Exception:
                pass
            self.view = "full"
            return True

    def set_tall(self, tall: bool) -> None:
        with self._lock:
            if self.tall != bool(tall):
                self.tall = bool(tall)
                if self.view == "mini":
                    self._place_mini()
            if not tall and self.hide_after and self.view == "mini":    # the approval is answered: out of the way again
                self._hide()

    def _hide(self) -> None:
        """Minimise the RAM AI window, so only the work shows."""
        h = self.ramai
        self.hide_after = False
        if not h or not u32.IsWindow(h):
            return
        self._remember_mini()
        self.tall = False
        u32.SetWindowPos(h, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
        u32.ShowWindow(h, SW_SHOWMINNOACTIVE)
        self.view = "hidden"

    def hidden(self) -> bool:
        """True while the RAM AI window is out of sight because of a task (the voice badge shows then)."""
        h = self.ramai
        return bool(h and self.view == "hidden" and u32.IsWindow(h) and u32.IsIconic(h))

    def clear_point(self, x: int, y: int) -> None:
        """The agent is about to click at (x, y): if the small window is there, move it to the other side first, so the
        click reaches the app underneath."""
        badge = getattr(self.app, "indicator", None)
        if badge:
            badge.dodge(x, y)
        h = self.ramai
        if self.view != "mini" or not h or not u32.IsWindow(h) or u32.IsIconic(h):
            return
        l, t, r, b = _rect(h)
        if not (l - 8 <= x <= r + 8 and t - 8 <= y <= b + 8):
            return
        al, at, ar, ab = self.area
        w, hh = r - l, b - t
        nx = al + 16 if (l + r) / 2 > (al + ar) / 2 else ar - w - 16
        if nx <= x <= nx + w:                          # still in the way (very wide click area): other half vertically
            ny = at + 16 if (t + b) / 2 > (at + ab) / 2 else ab - hh - 16
            u32.SetWindowPos(h, HWND_TOPMOST, l, ny, w, hh, SWP_NOACTIVATE)
        else:
            u32.SetWindowPos(h, HWND_TOPMOST, nx, t, w, hh, SWP_NOACTIVATE)
        time.sleep(0.05)

    # ------------------------------------------------------------ task start / end
    def start(self) -> None:
        with self._lock:
            self.users += 1
            mode = self.mode()
            if self.users > 1 or mode == "off":
                return
            h = self._find_ramai(minimised_too=mode in ("hide", "mini"))
            if not h:
                return                                   # no RAM AI window (terminal use): nothing to arrange
            iconic = bool(u32.IsIconic(h))
            if iconic:
                u32.ShowWindow(h, SW_RESTORE)
            self.ramai, self.saved = h, (_rect(h), bool(u32.IsZoomed(h)), iconic)
            self.area = work_area(h)
            self.tall = False
            self.hide_after = False
            if mode == "hide":
                self.view = "hidden"
                u32.ShowWindow(h, SW_SHOWMINNOACTIVE)        # the work window is what the user sees
                return
            if mode == "mini":
                self.view = None
                self._place_mini()
                return
            self.view = "side"
            al, at, ar, ab = self.area
            w = dock_width(ar - al)
            self.dock_left = ar - w
            if u32.IsZoomed(h):
                u32.ShowWindow(h, SW_RESTORE)
            u32.SetWindowPos(h, HWND_TOPMOST, self.dock_left, at, w, ab - at, SWP_NOACTIVATE | SWP_SHOWWINDOW)
            self._stop.clear()
            self._thread = threading.Thread(target=self._keep_left, name="ramai-dock", daemon=True)
            self._thread.start()

    # ------------------------------------------------------------ full view for apps that need the whole window
    def make_room(self, h: int) -> None:
        """The agent is about to read and click `h` (e.g. WhatsApp): give it the full screen. The docked RAM AI panel and
        anything else covering it are minimised, and the dock leaves this window alone from now on."""
        from . import view

        self.full.add(h)                   # first: the dock thread must not squeeze it while we maximise
        if self.ramai and u32.IsWindow(self.ramai) and not u32.IsIconic(self.ramai):
            u32.SetWindowPos(self.ramai, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
            u32.ShowWindow(self.ramai, view.SW_SHOWMINNOACTIVE)
        if not u32.IsZoomed(h):
            u32.ShowWindow(h, SW_MAXIMIZE)
        for w in view.clear_view(h):
            if w != self.ramai and w not in self.minimized:
                self.minimized.append(w)

    def reveal(self, hide_after: bool = False) -> None:
        """Bring the docked RAM AI panel back (an approval or question is waiting for the user, or the user called it).
        hide_after: it goes out of sight again once the approval is answered."""
        from . import uia

        for w in list(self.minimized):     # RAM AI window that was merely covering the work (not docked)
            if u32.IsWindow(w) and uia.is_ramai_window(w):
                u32.ShowWindow(w, SW_RESTORE)
                self.minimized.remove(w)
        h = self.ramai
        if h and u32.IsWindow(h) and self.view == "hidden":      # minimised for the task: back as the small window
            if u32.IsIconic(h):
                with self._lock:
                    self.hide_after = hide_after
                    self._place_mini()
            return
        if h and u32.IsWindow(h) and u32.IsIconic(h):
            if self.view == "mini":
                self._place_mini()
                return
            u32.ShowWindow(h, SW_RESTORE)
            if self.view == "full":
                return
            al, at, ar, ab = self.area
            u32.SetWindowPos(h, HWND_TOPMOST, self.dock_left, at, ar - self.dock_left, ab - at, SWP_NOACTIVATE | SWP_SHOWWINDOW)

    def stop(self, behind: bool = False) -> None:
        """behind: the task ended by opening something for the user: the RAM AI window goes back to its place behind that."""
        with self._lock:
            self.users = max(0, self.users - 1)
            if self.users:
                return
            from . import view

            front = u32.GetForegroundWindow() if behind else None
            front = front if self._is_work_window(front) else None
            view.restore(self.minimized)
            self.minimized.clear()
            self.full.clear()
            if not self.ramai:
                return
            self._stop.set()
            self._remember_mini()
            h, (rect, was_max, was_iconic) = self.ramai, self.saved
            self.ramai, self.view, self.tall, self.hide_after = None, None, False, False
            try:
                if u32.IsWindow(h):
                    l, t, r, b = rect
                    if u32.IsIconic(h):
                        u32.ShowWindow(h, SW_RESTORE)
                    u32.SetWindowPos(h, front or HWND_NOTOPMOST, l, t, r - l, b - t, SWP_NOACTIVATE)
                    if was_max:
                        u32.ShowWindow(h, SW_MAXIMIZE)
                    if front:
                        u32.SetWindowPos(h, front, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
                        from . import uia

                        uia.focus_window(front)
                    if was_iconic:                       # it was minimised before the task: minimised again
                        u32.ShowWindow(h, 7)             # SW_SHOWMINNOACTIVE
            except Exception:
                pass

    def status(self) -> dict:
        return {"docked": bool(self.ramai), "enabled": self.enabled(), "mode": self.mode(), "view": self.view if self.ramai else None}

    # ------------------------------------------------------------ keep the work on the left
    def _is_work_window(self, h) -> bool:
        from . import uia

        if not h or h == self.ramai or not u32.IsWindowVisible(h) or u32.IsIconic(h) or uia.is_ramai_window(h):
            return False
        ex, st = u32.GetWindowLongW(h, GWL_EXSTYLE), u32.GetWindowLongW(h, GWL_STYLE)
        if ex & WS_EX_TOOLWINDOW or ex & WS_EX_TOPMOST or not st & WS_CAPTION:
            return False
        return uia.classname(h) not in ("Shell_TrayWnd", "Progman", "WorkerW", "Windows.UI.Core.CoreWindow")

    def fit(self, h) -> bool:
        if not self.ramai or h in self.full or not self._is_work_window(h):
            return False
        p = plan(_rect(h), self.area, self.dock_left, bool(u32.IsZoomed(h)))
        if not p:
            return False
        if u32.IsZoomed(h):
            u32.ShowWindow(h, SW_RESTORE)
        x, y, w, hh = p
        u32.SetWindowPos(h, None, x, y, w, hh, SWP_NOZORDER | SWP_NOACTIVATE)
        return True

    def _keep_left(self):
        while not self._stop.wait(0.35):
            try:
                if self.ramai and not u32.IsWindow(self.ramai):
                    self.ramai = None
                    return
                self.fit(u32.GetForegroundWindow())
            except Exception:
                pass
