"""Wake word: say "Hey RAM AI" and hands-free voice switches on, as if you had pressed Ctrl+Alt+H.

It uses Windows' own speech recognizer with a short fixed list of phrases (a list constraint), which runs on this PC:
nothing is sent anywhere and no extra package or licence key is needed, so it works the same on a friend's PC.
A list recognizer maps every sound to the nearest phrase on its list, so the list also holds everyday decoy phrases
("hello", "thank you", ...); only a confident match on the wake phrase itself counts.

It is off until switched on in Settings (the microphone is never on unasked). While hands-free voice is on it stops
listening for the wake word, so the two never compete for the microphone, and it starts again when hands-free ends."""
from __future__ import annotations

import asyncio
import re
import threading
import time

DEFAULT_PHRASE = "hey ram ai"
# Everyday words a list recognizer can snap to instead of the wake phrase.
DECOYS = ["hello", "hi", "hey", "okay", "yes", "no", "thank you", "right", "good morning", "how are you", "ram", "hey man",
          "hey there", "what", "really", "come on", "one minute", "hang on", "i am", "today", "tell me", "hey brother"]
COOLDOWN = 4.0          # seconds after a wake before another one counts


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", (s or "").lower())).strip()


def variants(phrase: str) -> list[str]:
    """How a recognizer may write the phrase: 'hey ram ai' also as 'hey ramai', 'hey ram a i', 'ok ram ai'."""
    p = norm(phrase) or DEFAULT_PHRASE
    out = [p]
    if " ai" in p:
        out += [p.replace(" ai", "ai"), p.replace(" ai", " a i"), p.replace(" ai", " a.i.")]
    if p.startswith("hey "):
        out += ["ok " + p[4:], "okay " + p[4:], "hi " + p[4:]]
    seen, res = set(), []
    for v in out:
        if v not in seen:
            seen.add(v)
            res.append(v)
    return res


def is_wake(text: str, phrase: str, confidence: int, raw: float, min_raw: float = 0.55) -> bool:
    """confidence: Windows' SpeechRecognitionConfidence (0 High, 1 Medium, 2 Low, 3 Rejected)."""
    if confidence > 1 or raw < min_raw:
        return False
    return norm(text).replace(".", " ") in {norm(v) for v in variants(phrase)}


class WakeWord:
    """Background listener. on_wake() is called on its own thread."""

    def __init__(self, settings, on_wake, lang: str = "en-IN"):
        self.settings, self.on_wake, self.lang = settings, on_wake, lang
        self.hands_free = False          # set by the window while hands-free voice is on
        self.error = ""
        self.running = False
        self.heard_at = 0.0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------------ control
    @property
    def wanted(self) -> bool:
        return bool(self.settings.get("wake_word")) and not self.hands_free

    def status(self) -> dict:
        return {"enabled": bool(self.settings.get("wake_word")), "listening": self.running, "phrase": self.phrase,
                "error": self.error, "paused_for_hands_free": self.hands_free}

    @property
    def phrase(self) -> str:
        return norm(self.settings.get("wake_phrase") or DEFAULT_PHRASE) or DEFAULT_PHRASE

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="ramai-wake", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def set_hands_free(self, on: bool) -> None:
        self.hands_free = bool(on)

    def fire(self, text: str, confidence: int, raw: float) -> bool:
        """Called for each recognised phrase. True when it woke RAM AI."""
        if not self.wanted or not is_wake(text, self.phrase, confidence, raw):
            return False
        now = time.monotonic()
        if now - self.heard_at < COOLDOWN:
            return False
        self.heard_at = now
        try:
            self.on_wake()
        except Exception:
            pass
        return True

    # ------------------------------------------------------------------ the listening loop
    def _run(self) -> None:
        while not self._stop.is_set():
            if not self.wanted:
                self.running = False
                time.sleep(0.5)
                continue
            try:
                asyncio.run(self._session())
                self.error = ""
            except Exception as e:  # mic busy, recognizer missing, privacy switch: report it and try again later
                self.running = False
                self.error = _explain(e)
                for _ in range(30):
                    if self._stop.is_set() or not self.wanted:
                        break
                    time.sleep(1)

    async def _session(self) -> None:
        from winrt.windows.globalization import Language
        from winrt.windows.media.speechrecognition import SpeechRecognitionListConstraint, SpeechRecognizer

        try:
            r = SpeechRecognizer(Language(self.lang))
        except Exception:
            r = SpeechRecognizer()
        phrase = self.phrase
        r.constraints.append(SpeechRecognitionListConstraint(variants(phrase), "wake"))
        r.constraints.append(SpeechRecognitionListConstraint(DECOYS, "other"))
        comp = await r.compile_constraints_async()
        if int(comp.status) != 0:
            raise RuntimeError(f"Windows speech could not load the wake phrase (status {int(comp.status)}).")
        sess = r.continuous_recognition_session
        try:
            import datetime as dt

            sess.auto_stop_silence_timeout = dt.timedelta(hours=12)
        except Exception:
            pass
        ended = asyncio.Event()
        loop = asyncio.get_running_loop()

        def on_result(_s, args):
            res = args.result
            try:
                self.fire(res.text or "", int(res.confidence), float(res.raw_confidence))
            except Exception:
                pass

        def on_done(_s, _args):
            loop.call_soon_threadsafe(ended.set)

        t1 = sess.add_result_generated(on_result)
        t2 = sess.add_completed(on_done)
        await sess.start_async()
        self.running, self.error = True, ""
        try:
            while not ended.is_set() and self.wanted and phrase == self.phrase and not self._stop.is_set():
                await asyncio.sleep(0.25)
        finally:
            self.running = False
            try:
                if not ended.is_set():
                    await sess.stop_async()
            except Exception:
                pass
            try:
                sess.remove_result_generated(t1)
                sess.remove_completed(t2)
                r.close()
            except Exception:
                pass


def _explain(e: Exception) -> str:
    code = (getattr(e, "winerror", 0) or 0) & 0xFFFFFFFF
    if code in (0x80070005, 0x80045508):
        return "Microphone access is blocked. Settings > Privacy & security > Microphone: allow desktop apps."
    if code == 0x80045509:
        return ("Windows speech recognition is switched off. Settings > Privacy & security > Speech: "
                "turn on 'Online speech recognition'.")
    if isinstance(e, ImportError):
        return "Windows speech recognition is not available on this PC."
    return f"The wake word could not start: {e}"
