"""The see-through pointer: shows where RAM AI is working, apart from your own mouse.

Windows has only one real mouse pointer. This draws a second one in a small transparent window that clicks pass through and
that screen captures leave out, so RAM AI never reads its own drawing. While you are using the mouse, a click on an ordinary
button is made through Windows' accessibility interface and your pointer does not move; where an app does not offer that,
your pointer is borrowed for a moment and put back."""
from __future__ import annotations

import ctypes
import math
import queue
import threading
import time
from ctypes import wintypes

BUSY_SECONDS = 10.0       # you moved the mouse this recently: leave your pointer alone
GLIDE = 0.16              # seconds from one place to the next
RIPPLE = 0.40
HIDE_AFTER = 25.0         # nothing done for this long: disappear
WM_QUIT = 0x0012
WS_EX = 0x00080000 | 0x00000020 | 0x00000008 | 0x00000080 | 0x08000000   # layered, click-through, topmost, tool window, never active
EXCLUDE_FROM_CAPTURE = 0x11
COLOUR = (74, 144, 255)
HOT = 46                  # the pointer's tip inside the picture (before screen scaling)

u32, g32 = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
k32 = ctypes.WinDLL("kernel32")
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class _WNDCLASS(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("proc", WNDPROC), ("a", ctypes.c_int), ("b", ctypes.c_int),
                ("inst", wintypes.HINSTANCE), ("icon", wintypes.HANDLE), ("cursor", wintypes.HANDLE), ("brush", wintypes.HANDLE),
                ("menu", wintypes.LPCWSTR), ("name", wintypes.LPCWSTR)]


class _BLEND(ctypes.Structure):
    _fields_ = [("op", ctypes.c_byte), ("flags", ctypes.c_byte), ("alpha", ctypes.c_ubyte), ("fmt", ctypes.c_byte)]


class _BMI(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("w", wintypes.LONG), ("h", wintypes.LONG), ("planes", wintypes.WORD),
                ("bits", wintypes.WORD), ("comp", wintypes.DWORD), ("img", wintypes.DWORD), ("x", wintypes.LONG),
                ("y", wintypes.LONG), ("used", wintypes.DWORD), ("imp", wintypes.DWORD), ("pad", wintypes.DWORD)]


def _types() -> None:
    P, H = ctypes.POINTER, wintypes.HANDLE
    u32.DefWindowProcW.argtypes, u32.DefWindowProcW.restype = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM], LRESULT
    u32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD] + [ctypes.c_int] * 4 + [H, H, H, ctypes.c_void_p]
    u32.CreateWindowExW.restype = wintypes.HWND
    u32.RegisterClassW.argtypes = [P(_WNDCLASS)]
    u32.UpdateLayeredWindow.argtypes = [wintypes.HWND, H, P(wintypes.POINT), P(wintypes.SIZE), H, P(wintypes.POINT), wintypes.DWORD,
                                        P(_BLEND), wintypes.DWORD]
    u32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]
    u32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    u32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
    u32.DestroyWindow.argtypes = [wintypes.HWND]
    u32.WindowFromPoint.argtypes, u32.WindowFromPoint.restype = [wintypes.POINT], wintypes.HWND
    u32.GetAncestor.argtypes, u32.GetAncestor.restype = [wintypes.HWND, wintypes.UINT], wintypes.HWND
    u32.GetForegroundWindow.restype = wintypes.HWND
    g32.CreateCompatibleDC.argtypes, g32.CreateCompatibleDC.restype = [H], H
    g32.CreateDIBSection.argtypes = [H, P(_BMI), wintypes.UINT, P(ctypes.c_void_p), H, wintypes.DWORD]
    g32.CreateDIBSection.restype = H
    g32.SelectObject.argtypes, g32.SelectObject.restype = [H, H], H
    g32.DeleteObject.argtypes, g32.DeleteDC.argtypes = [H], [H]
    k32.GetModuleHandleW.restype = wintypes.HMODULE
    k32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]


_types()


# ------------------------------------------------------------------ pictures
def picture(label: str = "", ripple: float | None = None, scale: float = 1.0):
    """One frame: a soft glow, the arrow, an optional label, and (0..1) how far a click ring has spread."""
    from PIL import Image, ImageDraw, ImageFilter, ImageFont

    ss = 2                                   # drawn double size, then reduced: smooth edges
    k = scale * ss
    font = None
    text_w = 0
    label = " ".join(label.split())
    label = label if len(label) <= 40 else label[:39] + "…"
    if label:
        try:
            font = ImageFont.truetype("seguisb.ttf", round(13 * k))
        except OSError:
            font = ImageFont.load_default(round(13 * k))
        text_w = math.ceil(font.getlength(label))
    W, H = max(round(2 * HOT * k), round((HOT + 22 + 20) * k) + text_w), round((2 * HOT + 8) * k)
    c = HOT * k
    glow = Image.new("RGBA", (W, H), COLOUR + (0,))
    ImageDraw.Draw(glow).ellipse([c - 17 * k, c - 17 * k, c + 17 * k, c + 17 * k], fill=COLOUR + (95,))
    im = glow.filter(ImageFilter.GaussianBlur(7 * k))
    if ripple is not None:
        ring = Image.new("RGBA", (W, H), COLOUR + (0,))
        r = (8 + 32 * ripple) * k
        ImageDraw.Draw(ring).ellipse([c - r, c - r, c + r, c + r], outline=COLOUR + (round(230 * (1 - ripple)),), width=round(3 * k))
        im = Image.alpha_composite(im, ring)
    top = Image.new("RGBA", (W, H), COLOUR + (0,))
    d = ImageDraw.Draw(top)
    arrow = [(0, 0), (0, 22), (5.6, 17), (9.4, 25.4), (13.2, 23.7), (9.5, 15.6), (16.6, 15.2)]
    pts = [(c + x * k, c + y * k) for x, y in arrow]
    d.polygon(pts, fill=COLOUR + (150,))
    d.line(pts + pts[:2], fill=(255, 255, 255, 235), width=round(1.6 * k), joint="curve")
    if label:
        x0, y0 = c + 20 * k, c + 19 * k
        d.rounded_rectangle([x0, y0, x0 + text_w + 16 * k, y0 + 22 * k], radius=11 * k, fill=(18, 32, 58, 215))
        d.text((x0 + 8 * k, y0 + 11 * k), label, font=font, fill=(255, 255, 255, 245), anchor="lm")
    im = Image.alpha_composite(im, top)
    return im.resize((W // ss, H // ss), Image.LANCZOS)


def premultiplied(im) -> bytes:
    """Windows wants blue-green-red-alpha with the colours already multiplied by the alpha."""
    from PIL import Image, ImageChops

    r, g, b, a = im.split()
    r, g, b = (ImageChops.multiply(x, a) for x in (r, g, b))
    return Image.merge("RGBA", (b, g, r, a)).tobytes()


def draw(hwnd, im, at: tuple[int, int]) -> None:
    """Put a picture (with see-through parts) on the screen as this window, its top left corner at `at`."""
    w, h = im.size
    dc = g32.CreateCompatibleDC(None)
    bits = ctypes.c_void_p()
    info = _BMI(40, w, -h, 1, 32, 0, 0, 0, 0, 0, 0, 0)
    bmp = g32.CreateDIBSection(dc, ctypes.byref(info), 0, ctypes.byref(bits), None, 0)
    try:
        if not bmp:
            return
        data = premultiplied(im)
        ctypes.memmove(bits, data, len(data))
        old = g32.SelectObject(dc, bmp)
        u32.UpdateLayeredWindow(hwnd, None, ctypes.byref(wintypes.POINT(*at)), ctypes.byref(wintypes.SIZE(w, h)),
                                dc, ctypes.byref(wintypes.POINT(0, 0)), 0, ctypes.byref(_BLEND(0, 0, 255, 1)), 2)
        g32.SelectObject(dc, old)
    finally:
        if bmp:
            g32.DeleteObject(bmp)
        g32.DeleteDC(dc)


def overlay(name: str, loop, made=None) -> None:
    """Make a window that clicks pass through and screen captures leave out, and run loop(hwnd, scale, pump) on this thread.
    pump() handles its messages and is False once the window has to close."""
    try:
        u32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        pass
    inst = k32.GetModuleHandleW(None)
    proc = WNDPROC(lambda h, m, w, l: u32.DefWindowProcW(h, m, w, l))
    wc = _WNDCLASS(0, proc, 0, 0, inst, None, None, None, None, name)
    u32.RegisterClassW(ctypes.byref(wc))
    hwnd = u32.CreateWindowExW(WS_EX, name, None, 0x80000000, 0, 0, 1, 1, None, None, inst, None)
    if not hwnd:
        raise OSError(f"no window for {name}")
    msg = wintypes.MSG()

    def pump() -> bool:
        while u32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
            if msg.message == WM_QUIT:
                return False
            u32.DispatchMessageW(ctypes.byref(msg))
        return True

    try:
        if made:
            made(hwnd)
        if not u32.SetWindowDisplayAffinity(hwnd, EXCLUDE_FROM_CAPTURE):
            raise OSError("it would be read as part of the screen")
        loop(hwnd, max(1.0, (u32.GetDpiForSystem() or 96) / 96), pump)
    finally:
        u32.DestroyWindow(hwnd)
        u32.UnregisterClassW(name, inst)


def ease(p: float) -> float:
    p = min(1.0, max(0.0, p))
    return 1 - (1 - p) ** 3


# ------------------------------------------------------------------ pressing without the mouse
def on_the_screen(x: float, y: float) -> None:
    """Refuse a point outside the screens. The mouse would silently stop at the edge and press whatever is there: usually
    the taskbar."""
    from .policy import PolicyError

    m = u32.GetSystemMetrics
    l, t, w, h = m(76), m(77), m(78), m(79)
    if w > 0 and h > 0 and not (l <= x < l + w and t <= y < t + h):
        raise PolicyError(f"The place to click ({int(x)}, {int(y)}) is outside the screen, so nothing was clicked. Scroll it into view first.")


def press_control(x: int, y: int, wait: float = 2.5) -> str | None:
    """Press the ordinary button, link, menu item, tick box or tab at (x, y) through UI Automation, without the mouse.
    Returns its name, or None when nothing was pressed and a real click is needed."""
    root = u32.GetAncestor(u32.WindowFromPoint(wintypes.POINT(x, y)), 2)
    if not root or root != u32.GetForegroundWindow():
        return None                          # a real click also brings the window to the front; this would not
    got: dict = {}
    ready = threading.Event()

    def work():
        import comtypes

        try:
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        except OSError:
            pass
        try:
            from . import uia

            U, auto = uia.U, uia.uia()
            el = auto.ElementFromPoint(wintypes.tagPOINT(x, y))
            for _ in range(4):               # the point is often the text or icon inside the button
                if not el:
                    return
                kind = uia.CT_NAMES.get(el.CurrentControlType, "")
                l, t, r, b = uia.rect(el)
                if not (l <= x < r and t <= y < b) or not el.CurrentIsEnabled:
                    return
                if kind in ("edit", "document", "combobox", "listitem", "dataitem"):
                    return                   # where you click in these matters
                if kind in ("button", "hyperlink", "menuitem", "checkbox", "tabitem"):
                    tries = {"checkbox": [(U.UIA_TogglePatternId, U.IUIAutomationTogglePattern, "Toggle")],
                             "tabitem": [(U.UIA_SelectionItemPatternId, U.IUIAutomationSelectionItemPattern, "Select")]}
                    for pid, face, act in tries.get(kind, [(U.UIA_InvokePatternId, U.IUIAutomationInvokePattern, "Invoke")]):
                        pat = el.GetCurrentPattern(pid)
                        if pat:
                            go = getattr(pat.QueryInterface(face), act)
                            got["name"] = uia.name_of(el) or kind
                            got["sent"] = True       # from here on never click as well: it could press twice
                            go()
                            return
                    return
                el = uia.parent(el)
        except Exception as e:
            got["error"] = str(e)
        finally:
            ready.set()

    threading.Thread(target=work, name="ramai-press", daemon=True).start()
    if not ready.wait(wait) and not got.get("sent"):
        got["late"] = True
        return None
    return got["name"] if got.get("sent") else None


# ------------------------------------------------------------------ the pointer
class Pointer:
    def __init__(self, app=None, enabled: bool = True):
        self.app, self.enabled = app, enabled
        self.q: queue.Queue = queue.Queue()
        self.thread: threading.Thread | None = None
        self.hwnd = 0
        self.at: tuple[int, int] | None = None       # where RAM AI last worked
        self.left: tuple[int, int] | None = None     # where RAM AI left the real pointer, if it did
        self.visible = False
        self.hidden_from_capture = False
        self._lock = threading.Lock()
        self._raw: dict = {}

    def watched(self) -> bool:
        """The user wants to follow every step: move like a hand, not like a machine."""
        return self.app is not None and bool(self.app.settings.get("show_work", True))

    def travel(self, x: int, y: int) -> float:
        """Seconds the pointer takes to get there."""
        if not self.watched():
            return GLIDE
        p = wintypes.POINT()
        u32.GetCursorPos(ctypes.byref(p))
        a, b = self.at or (p.x, p.y)
        return max(0.25, min(0.7, 0.2 + math.hypot(x - a, y - b) / 2400))

    def on(self) -> bool:
        return self.enabled and (self.app is None or bool(self.app.settings.get("ai_pointer", True)))

    # ------------------------------------------------ what the tools use
    def glide(self, x: int, y: int, label: str = "", wait: bool = True) -> None:
        took = self.travel(x, y)
        if self.on():
            self._send(("go", int(x), int(y), label, took), took + 0.25 if wait else 0)
        self.at = (int(x), int(y))

    def tap(self) -> None:
        if self.on() and self.visible:
            self._send(("tap",), 0)

    def say(self, label: str) -> None:
        if self.on() and self.visible:
            self._send(("say", label), 0)

    def hide(self) -> None:
        if self.thread and self.thread.is_alive():
            self._send(("hide",), 0)
        self.at = self.left = None

    def you_are_busy(self) -> bool:
        """Are your hands on the mouse? Then your pointer should stay where it is."""
        tk = getattr(self.app, "takeover", None)
        return bool(tk and tk.hooked and time.monotonic() - max(tk.last_move, tk.last_action) < BUSY_SECONDS)

    def press(self, x: int, y: int, double: bool = False, button: str = "left", label: str = "", before=None) -> dict:
        """Click at (x, y). `before` is called just before the click and may raise to prevent it."""
        import pyautogui

        click = self._raw.get("click") or pyautogui.click
        label = label or ("Double-click" if double else "Right-click" if button == "right" else "Click")
        if self.watched() and not self.you_are_busy():       # your own mouse pointer travels along, as if you moved it
            took = self.travel(x, y)
            self.glide(x, y, label, wait=False)
            (self._raw.get("moveTo") or pyautogui.moveTo)(x, y, duration=took, tween=ease)
        else:
            self.glide(x, y, label)
        if before:
            before()
        busy = self.you_are_busy()
        if busy and not double and button == "left":
            name = press_control(x, y)
            if name is not None:
                self.tap()
                return {"how": "pressed without the mouse", "control": name[:80]}
        home = tuple(pyautogui.position())
        self.tap()
        self._clear(x, y)
        click(x, y, clicks=2 if double else 1, button=button)
        if busy and home != self.left and not self._corner(*home):
            time.sleep(0.04)
            pyautogui.platformModule._moveTo(*home)
            self.left = None
            return {"how": "mouse borrowed and put back"}
        self.left = (x, y)
        return {"how": "mouse"}

    def _clear(self, x: float, y: float) -> None:
        """The listening badge is for your clicks, never for RAM AI's own."""
        try:
            self.app.indicator.dodge(int(x), int(y))
        except Exception:
            pass

    @staticmethod
    def _corner(x: int, y: int) -> bool:
        w, h = u32.GetSystemMetrics(0), u32.GetSystemMetrics(1)
        return (x <= 1 or x >= w - 2) and (y <= 1 or y >= h - 2)     # would trip the fail-safe

    def wheel_home(self):
        """The wheel acts on what is under the real pointer. If your pointer was put back after the last click, go to where
        RAM AI is working first. Returns where to put it back, or None."""
        import pyautogui

        here = tuple(pyautogui.position())
        if not self.at or self.left is not None or here == self.at:
            return None
        pyautogui.platformModule._moveTo(*self.at)
        return here

    def follow(self) -> None:
        """Show the pointer for every tool that uses the mouse (WhatsApp, Outlook, scrolling ...), without changing what it does."""
        import pyautogui

        if self._raw:
            return
        self._raw = {"click": pyautogui.click, "moveTo": pyautogui.moveTo}
        raw_click, raw_move = pyautogui.click, pyautogui.moveTo

        def click(x=None, y=None, *a, **k):
            if isinstance(x, (int, float)) and isinstance(y, (int, float)):
                on_the_screen(x, y)
                self.glide(x, y, "Click", wait=self.watched())
                self._clear(x, y)
            self.tap()
            out = raw_click(x, y, *a, **k)
            self.left = tuple(pyautogui.position())
            return out

        def move(x=None, y=None, *a, **k):
            if isinstance(x, (int, float)) and isinstance(y, (int, float)):
                on_the_screen(x, y)
                self.glide(x, y, wait=False)
            out = raw_move(x, y, *a, **k)
            self.left = tuple(pyautogui.position())
            return out

        pyautogui.click, pyautogui.moveTo = click, move

    # ------------------------------------------------ its window (one thread owns it)
    def _send(self, cmd: tuple, wait: float) -> None:
        with self._lock:
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._run, name="ramai-pointer", daemon=True)
                self.thread.start()
        done = threading.Event()
        self.q.put((cmd, done))
        if cmd[0] == "go":
            self.visible = True
        if wait:
            done.wait(wait)

    def _run(self) -> None:
        try:
            overlay("RamAiPointer", self._loop, self._made)
        except Exception:
            self.enabled = False         # a drawing problem must never stop a task
        finally:
            self.hwnd, self.visible = 0, False
            while True:
                try:
                    self.q.get_nowait()[1].set()
                except queue.Empty:
                    break

    def _made(self, hwnd) -> None:
        self.hwnd = hwnd

    def _loop(self, hwnd, scale, pump) -> None:
        self.hidden_from_capture = True          # overlay() made sure of it
        hot = round(HOT * scale)
        pos, label, tapped, shown, last = None, "", None, False, time.monotonic()
        src = dst = None
        t0, took, waiter = 0.0, GLIDE, None
        drawn = None
        while pump():
            moving = dst is not None or tapped is not None
            try:
                cmd, done = self.q.get(timeout=0.008 if moving else 0.25)
            except queue.Empty:
                cmd = None
            now = time.monotonic()
            if cmd:
                last = now
                if cmd[0] == "go":
                    if waiter:
                        waiter.set()
                    label, dst, t0, waiter, took = cmd[3], (cmd[1], cmd[2]), now, done, cmd[4]
                    if pos is None:
                        p = wintypes.POINT()
                        u32.GetCursorPos(ctypes.byref(p))
                        pos = (p.x, p.y)                 # it comes out of your own pointer
                    src = pos
                else:
                    if cmd[0] == "tap":
                        tapped = now
                    elif cmd[0] == "say":
                        label = cmd[1]
                    elif cmd[0] == "hide":
                        u32.ShowWindow(hwnd, 0)
                        pos = dst = tapped = drawn = None
                        shown = self.visible = False
                    done.set()
            if dst is not None:
                p = ease((now - t0) / took)
                pos = (round(src[0] + (dst[0] - src[0]) * p), round(src[1] + (dst[1] - src[1]) * p))
                if now - t0 >= took:
                    pos, dst = dst, None
            if pos is not None:
                step = None
                if tapped is not None:
                    step = (now - tapped) / RIPPLE
                    if step >= 1:
                        step = tapped = None
                want = (label, None if step is None else round(step * 12))
                if want != drawn:
                    draw(hwnd, picture(label, None if step is None else step, scale), (pos[0] - hot, pos[1] - hot))
                    drawn = want
                else:
                    u32.SetWindowPos(hwnd, None, pos[0] - hot, pos[1] - hot, 0, 0, 0x0001 | 0x0004 | 0x0010)
                if not shown:
                    u32.ShowWindow(hwnd, 4)
                    shown = True
                if cmd:                                  # stay above a window that has just opened
                    u32.SetWindowPos(hwnd, wintypes.HWND(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
            if dst is None and waiter:
                waiter.set()
                waiter = None
            if shown and now - last > HIDE_AFTER:
                u32.ShowWindow(hwnd, 0)
                pos = drawn = None
                shown = self.visible = False
