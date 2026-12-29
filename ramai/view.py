"""A clear view for the agent: whatever sits on top of the window it is working in gets minimised (not closed), and is
brought back when the task ends. Nothing is ever clicked or closed in the blocking window."""
from __future__ import annotations

import ctypes
import os
import time
from ctypes import wintypes

u32 = ctypes.windll.user32
GW_HWNDPREV, GW_OWNER = 3, 4
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW, WS_EX_TRANSPARENT = 0x00000080, 0x00000020
SW_MAXIMIZE, SW_SHOWNOACTIVATE, SW_SHOWMINNOACTIVE = 3, 4, 7
DWMWA_CLOAKED = 14
SHELL_CLASSES = {"Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW", "Windows.UI.Core.CoreWindow", "TkTopLevel",
                 "XamlExplorerHostIslandWindow", "NotifyIconOverflowWindow"}

u32.GetWindow.restype = wintypes.HWND
u32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]


def rect(h) -> tuple[int, int, int, int]:
    r = wintypes.RECT()
    u32.GetWindowRect(h, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def _pid(h) -> int:
    p = wintypes.DWORD()
    u32.GetWindowThreadProcessId(wintypes.HWND(h), ctypes.byref(p))
    return p.value


def _class(h) -> str:
    b = ctypes.create_unicode_buffer(256)
    u32.GetClassNameW(wintypes.HWND(h), b, 256)
    return b.value


def _cloaked(h) -> bool:
    v = ctypes.c_int(0)
    try:
        ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(h), DWMWA_CLOAKED, ctypes.byref(v), ctypes.sizeof(v))
    except Exception:
        return False
    return bool(v.value)


def overlap(a, b) -> int:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return max(0, w) * max(0, h)


def blockers(target: int) -> list[int]:
    """Visible windows lying ON TOP of `target` and covering a real part of it. Its own dialogs and pop-ups, the taskbar,
    tool windows and invisible system windows do not count."""
    tr, tpid, mine = rect(target), _pid(target), os.getpid()
    area = max(1, (tr[2] - tr[0]) * (tr[3] - tr[1]))
    out, h, seen = [], u32.GetWindow(target, GW_HWNDPREV), 0
    while h and seen < 2000:
        seen += 1
        try:
            if (u32.IsWindowVisible(h) and not u32.IsIconic(h) and not _cloaked(h) and _pid(h) not in (tpid, mine)
                    and u32.GetWindow(h, GW_OWNER) != target and _class(h) not in SHELL_CLASSES
                    and not u32.GetWindowLongW(h, GWL_EXSTYLE) & (WS_EX_TOOLWINDOW | WS_EX_TRANSPARENT)):
                o = overlap(rect(h), tr)
                if o > 20000 and o > area * 0.03:
                    out.append(h)
        except Exception:
            pass
        h = u32.GetWindow(h, GW_HWNDPREV)
    return out


def clear_view(target: int, keep: set | None = None) -> list[int]:
    """Minimise everything covering `target` (except `keep`). Returns the windows that were minimised (to restore later)."""
    done = []
    for h in blockers(target):
        if keep and h in keep:
            continue
        u32.ShowWindow(h, SW_SHOWMINNOACTIVE)
        done.append(h)
    return done


class _LastInput(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def idle_seconds() -> float:
    """How long since the last keyboard or mouse input."""
    i = _LastInput(ctypes.sizeof(_LastInput), 0)
    if not u32.GetLastInputInfo(ctypes.byref(i)):
        return 0.0
    return ((ctypes.windll.kernel32.GetTickCount() - i.dwTime) & 0xFFFFFFFF) / 1000


def unpark_mouse(min_idle: float = 2.0) -> bool:
    """A pointer left resting in a screen corner trips the automation fail-safe and stops every task. If nobody has touched
    the PC for a moment, move it to the middle. (Throwing the mouse into a corner while a task runs still stops it.)"""
    p = wintypes.POINT()
    if not u32.GetCursorPos(ctypes.byref(p)):
        return False
    w, h = u32.GetSystemMetrics(0), u32.GetSystemMetrics(1)
    if not ((p.x <= 1 or p.x >= w - 2) and (p.y <= 1 or p.y >= h - 2)) or idle_seconds() < min_idle:
        return False
    u32.SetCursorPos(w // 2, h // 2)
    return True


def window_at(x: int, y: int) -> int:
    """The top-level window a click at (x, y) would reach (click-through overlays do not count); 0 if unknown."""
    try:
        w = ctypes.WinDLL("user32")
        w.WindowFromPoint.argtypes, w.WindowFromPoint.restype = [wintypes.POINT], wintypes.HWND
        w.GetAncestor.argtypes, w.GetAncestor.restype = [wintypes.HWND, wintypes.UINT], wintypes.HWND
        h = w.WindowFromPoint(wintypes.POINT(int(x), int(y)))
        return int(w.GetAncestor(h, 2) or 0) if h else 0
    except Exception:
        return 0


def title_of(h: int) -> str:
    """A window's title, or its class name when it has none (for telling the user which window is in the way)."""
    try:
        w = ctypes.WinDLL("user32")
        w.GetWindowTextW.argtypes = w.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        b = ctypes.create_unicode_buffer(200)
        return (b.value if h and w.GetWindowTextW(h, b, 200) else (b.value if h and w.GetClassNameW(h, b, 200) else "")).strip()
    except Exception:
        return ""


FLYOUTS = {"searchhost.exe", "searchapp.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe", "shellhost.exe"}


def _exe(h) -> str:
    """The program file name behind a window, in small letters."""
    k = ctypes.WinDLL("kernel32")
    k.OpenProcess.restype, k.CloseHandle.argtypes = wintypes.HANDLE, [wintypes.HANDLE]
    k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    p = k.OpenProcess(0x1000, False, _pid(h))
    if not p:
        return ""
    try:
        b, n = ctypes.create_unicode_buffer(600), wintypes.DWORD(600)
        return b.value.rsplit("\\", 1)[-1].lower() if k.QueryFullProcessImageNameW(p, 0, b, ctypes.byref(n)) else ""
    finally:
        k.CloseHandle(p)


def close_flyout(min_idle: float = 1.5) -> bool:
    """Windows' own panels (Search, Start, Quick settings, notifications) hold the keyboard and cannot be minimised: close the
    one in front with Esc, unless the user is using it right now."""
    fg = u32.GetForegroundWindow()
    if not fg or _exe(fg) not in FLYOUTS or idle_seconds() < min_idle or u32.GetForegroundWindow() != fg:
        return False
    u32.keybd_event(0x1B, 0, 0, 0)
    u32.keybd_event(0x1B, 0, 2, 0)
    time.sleep(0.35)
    return u32.GetForegroundWindow() != fg


def free_foreground(target: int, min_idle: float = 3.0) -> int | None:
    """Another window is holding the keyboard and will not give it up: minimise it, but only if the user is not using the
    PC right now. Returns the window that was moved."""
    if u32.GetForegroundWindow() != target and close_flyout():
        return None
    fg = u32.GetForegroundWindow()
    if not fg or fg == target or _class(fg) in SHELL_CLASSES or idle_seconds() < min_idle:
        return None
    u32.ShowWindow(fg, 6)  # SW_MINIMIZE (also activates the next window)
    return fg


def restore(windows) -> None:
    for h in list(windows):
        try:
            if u32.IsWindow(h) and u32.IsIconic(h):
                u32.ShowWindow(h, SW_SHOWNOACTIVATE)
        except Exception:
            pass


def wait_stable(h: int, timeout: float = 2.0, still: float = 0.45) -> bool:
    """Wait until the window has stopped moving / resizing (so what is read is still there when it is clicked)."""
    end = time.time() + timeout
    last, since = rect(h), time.time()
    while time.time() < end:
        time.sleep(0.08)
        now = rect(h)
        if now != last:
            last, since = now, time.time()
        elif time.time() - since >= still:
            return True
    return False
