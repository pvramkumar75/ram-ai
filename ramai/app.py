"""Application container: wires services together; control indicator and emergency-stop hotkey."""
from __future__ import annotations

import asyncio
import ctypes
import queue
import threading
import time
from ctypes import wintypes

from .core import DB, SecretStore, Settings, data_dir
from .engine import ApprovalManager, Executor, Orchestrator, register_system
from .policy import Policy
from .providers import DeepSeek, Vision
from .tools import apps, chatai, code, computer, docs, files, outlook, outlook_tools, schedule_tools, scroll, skills, web, whatsapp
from .tools.base import Registry
from . import remote, routing
from .repair import Repairs

TERMINAL = {"Completed", "Failed", "Cancelled", "Incomplete"}


class Indicator:
    """Always-on-top banner shown while the agent controls mouse/keyboard."""

    def __init__(self, enabled: bool = True):
        self.q: queue.Queue = queue.Queue()
        self.enabled = enabled
        self.thread = None
        self.visible = False
        self._voice = None            # the voice badge: None, "on" or "muted"

    def _run(self):
        try:
            import tkinter as tk

            root = tk.Tk()
            root.overrideredirect(True)
            root.attributes("-topmost", True)
            root.configure(bg="#b00020")
            lbl = tk.Label(root, text="", fg="white", bg="#b00020", font=("Segoe UI", 11, "bold"), padx=14, pady=5)
            lbl.pack()
            root.withdraw()
            badge = tk.Toplevel(root)       # voice badge: lets you see that voice is on while RAM AI's window is minimised
            badge.overrideredirect(True)
            badge.attributes("-topmost", True)
            badge.attributes("-alpha", 0.94)
            blbl = tk.Label(badge, text="", fg="white", font=("Segoe UI", 10, "bold"), padx=12, pady=5)
            blbl.pack()
            badge.withdraw()
            try:       # clicks pass through it: the agent's own clicks must never land on a badge
                u = ctypes.windll.user32
                hw = u.GetParent(badge.winfo_id()) or badge.winfo_id()
                u.SetWindowLongW(hw, -20, u.GetWindowLongW(hw, -20) | 0x00080000 | 0x00000020 | 0x08000000 | 0x00000080)
            except Exception:
                pass

            def place_badge():
                badge.update_idletasks()
                r = wintypes.RECT()
                ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(r), 0)      # SPI_GETWORKAREA
                badge.geometry(f"+{r.right - badge.winfo_reqwidth() - 16}+{r.bottom - badge.winfo_reqheight() - 14}")

            def poll():
                try:
                    while True:
                        cmd, text = self.q.get_nowait()
                        if cmd == "voice":
                            if not text:
                                badge.withdraw()
                            else:
                                muted = text == "muted"
                                bg = "#8a5a00" if muted else "#0b6b3a"
                                blbl.config(bg=bg, text=("\u25cf MUTED \u00b7 voice is still on and listening   (Ctrl+Alt+M to unmute)" if muted
                                                       else "\u25cf VOICE ON \u00b7 listening   (Ctrl+Alt+M mutes it, Ctrl+Alt+H turns it off)"))
                                badge.configure(bg=bg)
                                place_badge()
                                badge.deiconify()
                        elif cmd == "show":
                            lbl.config(text="● " + text)
                            root.update_idletasks()
                            w = root.winfo_reqwidth()
                            root.geometry(f"+{(root.winfo_screenwidth() - w) // 2}+0")
                            root.deiconify()
                        elif cmd == "hide":
                            root.withdraw()
                        elif cmd == "quit":
                            root.destroy()
                            return
                except queue.Empty:
                    pass
                root.after(120, poll)

            poll()
            root.mainloop()
        except Exception:
            pass

    def show(self, text: str):
        if not self.enabled:
            return
        if not self.thread:
            self.thread = threading.Thread(target=self._run, daemon=True)
            self.thread.start()
        self.visible = True
        self.q.put(("show", text))

    def hide(self):
        if self.thread:
            self.q.put(("hide", ""))
        self.visible = False

    def voice(self, state: str | None) -> None:
        """The small badge at the bottom right: None (gone), "on" (voice is listening) or "muted" (listening, not speaking)."""
        if not self.enabled or state == self._voice:
            return
        self._voice = state
        if not self.thread:
            if not state:
                return
            self.thread = threading.Thread(target=self._run, daemon=True)
            self.thread.start()
        self.q.put(("voice", state or ""))


def badge_state(v: dict) -> str | None:
    """What the voice badge shows: "on" or "muted" while hands-free voice is on and RAM AI's window is out of sight, else nothing
    (when the window is in view it shows the same thing itself)."""
    return ("muted" if v.get("muted") else "on") if v.get("on") and v.get("hidden") else None


class VoiceKey:
    """Ctrl+Alt+H: tells the RAM AI window to switch hands-free voice on or off. Pressed with no window open, it opens one."""

    FRESH = 30.0     # a window that opens this soon after the press still reacts to it (Edge can be slow to start)

    def __init__(self, app=None):
        self.app = app
        self.n, self.at, self.ok = 0, 0.0, False      # ok: Windows gave us the shortcut (another program may own it)
        self.waiting, self.seen = 0, 0.0              # windows listening right now / when one last was
        self.taken = 0                                # the last press a window already reacted to (a reloaded window must not repeat it)
        self.open_window = None                       # set at start-up
        self.kind = "key"                             # what the last signal was: "key" (Ctrl+Alt+H, on/off) or "wake" (on only)

    def wake(self) -> None:
        """The wake phrase was heard: switch hands-free ON (never off), showing the window. The short sound comes at once,
        so you know it heard you while the window gets ready (Edge may not speak first in a window nobody clicked)."""
        self.press("wake")
        try:
            import winsound

            winsound.PlaySound("SystemAsterisk", winsound.SND_ALIAS | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        except Exception:
            pass

    def press(self, kind: str = "key") -> None:
        """Called on the hotkey thread (or the wake-word thread)."""
        here = self.waiting > 0 or time.monotonic() - self.seen < 3
        self.kind = kind
        self.n, self.at = self.n + 1, time.monotonic()
        try:
            if here:
                self._show()
            elif self.open_window:
                self.open_window()
        except Exception:
            pass

    def _show(self) -> None:
        """The microphone must never be on unseen: bring a minimised window back, without taking the keyboard."""
        dock = getattr(self.app, "dock", None)
        if dock and dock.ramai:
            dock.reveal()
            return
        from . import uia

        for h, _t in uia.windows():
            if uia.is_ramai_window(h) and uia.classname(h) != "TkTopLevel":
                u = ctypes.windll.user32
                if u.IsIconic(h):
                    u.ShowWindow(h, 4)      # SW_SHOWNOACTIVATE
                if self.kind == "wake":     # it may be behind other windows: put it on top of them, still without the keyboard
                    for after in (-1, -2):  # HWND_TOPMOST, then HWND_NOTOPMOST
                        u.SetWindowPos(ctypes.c_void_p(h), ctypes.c_void_p(after), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
                    break

    async def wait(self, after: int, seconds: float = 25.0) -> dict:
        if after < 0:       # a window that has just opened
            self.seen = time.monotonic()
            fresh = self.n > self.taken and time.monotonic() - self.at < self.FRESH
            self.taken = self.n
            return {"n": self.n, "ok": self.ok, "pressed": fresh, "wake": self.kind == "wake"}
        self.waiting += 1
        try:
            end = time.monotonic() + seconds
            while self.n == after and time.monotonic() < end:
                await asyncio.sleep(0.1)
        finally:
            self.waiting -= 1
            self.seen = time.monotonic()
        self.taken = self.n
        return {"n": self.n, "ok": self.ok, "pressed": self.n != after, "wake": self.kind == "wake"}


def start_hotkey(callback, takeover=None, voice_key=None, mute=None) -> threading.Thread | None:
    """Global hotkeys: Ctrl+Alt+Q emergency stop; Ctrl+Alt+P take control / resume (pause the agent while you fix something);
    Ctrl+Alt+H hands-free voice on / off; Ctrl+Alt+M mute / unmute its spoken replies (it keeps listening)."""

    def run():
        u = ctypes.windll.user32
        if not u.RegisterHotKey(None, 1, 0x0001 | 0x0002 | 0x4000, ord("Q")):  # ALT|CTRL|NOREPEAT
            return
        u.RegisterHotKey(None, 2, 0x0001 | 0x0002 | 0x4000, ord("P"))
        if voice_key is not None:
            voice_key.ok = bool(u.RegisterHotKey(None, 3, 0x0001 | 0x0002 | 0x4000, ord("H")))
        if mute is not None:
            u.RegisterHotKey(None, 4, 0x0001 | 0x0002 | 0x4000, ord("M"))
        msg = wintypes.MSG()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
            if msg.message == 0x0312:
                if msg.wParam == 2:
                    if takeover is not None:
                        takeover.set_paused(not takeover.paused)
                elif msg.wParam == 3:
                    if voice_key is not None:
                        voice_key.press()
                elif msg.wParam == 4:
                    if mute is not None:
                        mute()
                else:
                    callback()

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


class App:
    def __init__(self, indicator: bool = True):
        self.data_path = data_dir()
        self.settings = Settings()
        self.secrets = SecretStore()
        self.db = DB()
        from .people import People

        self.people = People(self.db)
        from .takeover import Takeover

        self.takeover = Takeover(self)
        from .pointer import Pointer

        self.pointer = Pointer(self, enabled=indicator)
        if indicator:
            self.pointer.follow()
        self.voice_key = VoiceKey(self)
        from .wake import WakeWord

        self.wake = WakeWord(self.settings, self.voice_key.wake)   # the phrase is English, so it listens in English (en-IN)
        from .dock import Dock

        self.dock = Dock(self)
        from .teach import Recorder

        self.teach = Recorder(self)
        try:
            self.people.bootstrap_from_audit()  # first run: learn who you already mailed / messaged through RAM AI
        except Exception:
            pass
        self.policy = Policy(self.settings)
        self.deepseek = DeepSeek(self.settings, self.secrets)
        self.vision = Vision(self.settings, self.secrets)
        self.global_stop = threading.Event()
        self.screen_state: dict | None = None
        self.last_screenshot: bytes | None = None
        self.screenshot_sharing = True
        self.stale = ""          # set when newer program files are on disk but this copy was too busy to restart (why)
        self.pairing: dict | None = None
        self.thinking: dict[str, float] = {}  # task_id -> time the model started thinking
        self.loop: asyncio.AbstractEventLoop | None = None
        self.indicator = Indicator(indicator)
        if indicator:
            threading.Thread(target=self._voice_badge, name="ramai-voice-badge", daemon=True).start()
        self.approvals = ApprovalManager(self)
        self.registry = Registry()
        self.start_apps = apps.StartApps()
        self.start_apps.start_background()
        from . import uia as _uia

        self.work = _uia.WorkWindowTracker()
        if indicator:
            self.work.start()
        computer.register(self.registry)
        files.register(self.registry)
        apps.register(self.registry)
        apps.register_ocr(self.registry)
        apps.register_copy(self.registry)
        scroll.register(self.registry)
        schedule_tools.register(self.registry)
        code.register(self.registry)
        if indicator:
            code.ensure_workspace_background()
        skills.register(self.registry)
        chatai.register(self.registry)
        docs.register(self.registry)
        web.register(self.registry)
        routing.register(self.registry)
        outlook_tools.register(self.registry)
        whatsapp.register(self.registry)
        remote.register(self.registry)
        register_system(self.registry)
        self.executor = Executor(self, self.registry)
        self.orchestrator = Orchestrator(self)
        from .scheduler import Scheduler

        self.scheduler = Scheduler(self)
        self.outlook = outlook.OutlookAuth(self)
        self.whatsapp = whatsapp.WhatsApp(self)
        self.remote_server = remote.RemoteServer(self)
        from .telegram import Telegram

        self.telegram = Telegram(self)
        from .learn import Lessons
        from .updates import Updates

        self.lessons = Lessons(self)
        self.repairs = Repairs(self)
        self.updates = Updates(self)
        self.policy.settings.get("output_dir") and self._ensure_output()

    def muted(self) -> bool:
        """RAM AI keeps listening but does not speak (Settings: Speak replies)."""
        return self.settings.get("voice_replies", True) is False

    def set_muted(self, muted: bool) -> bool:
        self.settings.set("voice_replies", not muted)
        try:
            self.db.audit(None, self.device_name, "voice_muted" if muted else "voice_unmuted", None, {})
        except Exception:
            pass
        return self.muted()

    def toggle_mute(self) -> bool:
        return self.set_muted(not self.muted())

    def voice_state(self) -> dict:
        """What the voice badge shows: hands-free on or off, muted or not, and whether RAM AI's window is out of sight."""
        hidden = False
        try:
            hidden = self.dock.hidden()
        except Exception:
            pass
        return {"on": bool(self.wake.hands_free), "muted": self.muted(), "hidden": hidden}

    def _voice_badge(self) -> None:
        """While RAM AI's window is minimised for a task, a small badge shows that voice is on (and whether it is muted)."""
        last = None
        while True:
            time.sleep(0.6)
            try:
                v = self.voice_state()
                state = badge_state(v)
                if state != last:
                    last = state
                    self.indicator.voice(state)
            except Exception:
                pass

    def _ensure_output(self):
        try:
            from pathlib import Path

            Path(self.settings.get("output_dir")).mkdir(parents=True, exist_ok=True)
        except OSError:
            pass

    @property
    def device_name(self) -> str:
        return self.settings.get("device_name") or "This PC"

    def remote_url(self) -> str:
        r = self.settings.get("remote")
        return f"https://{r['bind']}:{r['port']}" if r.get("enabled") and r.get("bind") else ""

    def set_task_state(self, tid: str, state: str) -> None:
        row = self.db.one("SELECT state FROM tasks WHERE id=?", (tid,))
        if row and row["state"] not in TERMINAL:
            self.db.exec("UPDATE tasks SET state=?,updated=? WHERE id=?", (state, time.time(), tid))

    def add_peer(self, peer: dict, secret: str) -> None:
        peers = [p for p in self.settings.get("peers", []) if p["id"] != peer["id"]]
        peers.append(peer)
        self.settings.set("peers", peers)
        self.secrets.set(f"peer:{peer['id']}", secret)

    def remove_peer(self, pid: str) -> None:
        self.settings.set("peers", [p for p in self.settings.get("peers", []) if p["id"] != pid])
        self.secrets.delete(f"peer:{pid}")
        self.db.audit(None, self.device_name, "peer_revoked", None, {"id": pid})

    def configured(self) -> bool:
        return self.deepseek.ready() and bool(self.settings.get("device_name")) and bool(self.settings.get("user_name"))
