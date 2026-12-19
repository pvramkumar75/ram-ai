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
from collections import deque

from .mic import Mic, Silence

DEFAULT_PHRASE = "hey ram ai"
# Everyday words a list recognizer can snap to instead of the wake phrase.
DECOYS = ["hello", "hi", "hey", "okay", "yes", "no", "thank you", "right", "good morning", "how are you", "ram", "hey man",
          "hey there", "what", "really", "come on", "one minute", "hang on", "i am", "today", "tell me", "hey brother"]
COOLDOWN = 4.0          # seconds after a wake before another one counts
AGAIN = 8.0             # seconds in which a second faint hearing counts
PROBLEMS = {1: "too much background noise", 2: "no sound from the microphone", 3: "the sound is too loud", 4: "the sound is too quiet",
            5: "the speech is too fast", 6: "the speech is too slow"}      # SpeechRecognitionAudioProblem
START_WAIT = 12.0       # seconds Windows gets to load the phrase, and again to open the microphone
STOP_WAIT = 3.0         # and to let go of it
ENDED = {1: "the language is not supported", 2: "the language does not match", 3: "the phrase could not be loaded",
         4: "the sound quality is too low", 5: "it was cancelled", 6: "Windows gave no reason", 9: "there is no internet connection",
         10: "the microphone is not available (another app may be using it)"}       # SpeechRecognitionResultStatus


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", (s or "").lower())).strip()


GREETINGS = ("hey", "hi", "hello", "ok", "okay")


def name_of(phrase: str) -> str:
    """The phrase without its greeting: 'hi alexa' -> 'alexa'."""
    p = norm(phrase) or DEFAULT_PHRASE
    first, _, rest = p.partition(" ")
    return rest if first in GREETINGS and rest else p


def alone(phrase: str) -> str:
    """The name when it may be said without a greeting: not when it is short or an everyday word."""
    n = name_of(phrase)
    return n if len(n.replace(" ", "")) >= 5 and n not in DECOYS else ""


def variants(phrase: str) -> list[str]:
    """Everything that counts as the phrase. People rarely say the same greeting every time, so 'hi alexa' also covers
    'hey alexa', 'ok alexa' and 'alexa'; 'hey ram ai' also how a recognizer may write it ('hey ramai', 'hey ram a i')."""
    p, n = norm(phrase) or DEFAULT_PHRASE, name_of(phrase)
    out = [p]
    if " ai" in p:
        out += [p.replace(" ai", "ai"), p.replace(" ai", " a i"), p.replace(" ai", " a.i.")]
    if n != p:
        out += [g + " " + n for g in GREETINGS]
    if alone(phrase):
        out.append(n)
    seen, res = set(), []
    for v in out:
        if v not in seen:
            seen.add(v)
            res.append(v)
    return res


def matches(text: str, phrase: str) -> bool:
    return norm(text).replace(".", " ") in {norm(v) for v in variants(phrase)}


def is_wake(text: str, phrase: str, confidence: int, raw: float, strict: bool = False) -> bool:
    """Is one hearing of the phrase enough? confidence: Windows' SpeechRecognitionConfidence (0 High, 1 Medium, 2 Low,
    3 Rejected); raw: its score from 0 to 1. Most PCs have only the US English recognizer, which scores an Indian voice
    low even when it picks the right words: clear, deliberate tries measured 0.01 to 0.38, nearly all of them "Low"."""
    if confidence > 2 or not matches(text, phrase):
        return False
    if strict:
        return confidence <= 1 and raw >= 0.3
    return confidence <= 1 or raw >= 0.2


class MicSilent(RuntimeError):
    """The session runs but the microphone sends nothing."""


class WakeWord:
    """Background listener. on_wake() is called on its own thread."""

    def __init__(self, settings, on_wake, lang: str = "en-IN"):
        self.settings, self.on_wake, self.lang = settings, on_wake, lang
        self.hands_free = False          # set by the window while hands-free voice is on
        self.error = ""
        self.running = False
        self.heard_at = 0.0
        self.sound_at = 0.0              # when Windows last reported any sound from the microphone
        self.states: deque = deque(maxlen=12)    # what the recognizer reported about itself, for diagnosis
        self.mic = -1                    # SpeechRecognizerState now: 0 idle (not capturing), 1 and up: the microphone is open
        self.faint = (0.0, 0.0)          # the last hearing that was too faint to count: when, score
        self.problem = ""                # what Windows says is wrong with the sound
        self.heard: deque = deque(maxlen=12)     # the last phrases from its own list (never free speech), memory only
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------------ control
    @property
    def wanted(self) -> bool:
        return bool(self.settings.get("wake_word")) and not self.hands_free

    def status(self) -> dict:
        now = time.time()
        return {"heard": [{**h, "ago": round(now - h["at"])} for h in self.heard], "problem": self.problem,
                "mic": self.mic, "states": [(s, round(now - t, 1)) for s, t in self.states],
                "sound_ago": round(now - self.sound_at) if self.sound_at else None, "say": variants(self.phrase)[0], "name": alone(self.phrase),
                "enabled": bool(self.settings.get("wake_word")), "listening": self.running, "phrase": self.phrase,
                "error": self.error, "paused_for_hands_free": self.hands_free}

    @property
    def phrase(self) -> str:
        return norm(self.settings.get("wake_phrase") or DEFAULT_PHRASE) or DEFAULT_PHRASE

    def start(self) -> None:
        self._stop.clear()
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="ramai-wake", daemon=True)
        self._thread.start()

    def stop(self, wait: float = 0.0) -> None:
        """wait: seconds to let Windows close the microphone. A program that just vanishes while listening can leave the
        next one with a microphone that sends nothing."""
        self._stop.set()
        if wait and self._thread and self._thread.is_alive():
            self._thread.join(wait)

    def set_hands_free(self, on: bool) -> None:
        self.hands_free = bool(on)

    def fire(self, text: str, confidence: int, raw: float) -> bool:
        """Called for each recognised phrase. True when it woke RAM AI."""
        if not norm(text):
            return False             # Windows heard speech but nothing on the list
        now, strict = time.monotonic(), bool(self.settings.get("wake_strict"))
        near = confidence <= 2 and matches(text, self.phrase)
        woke = is_wake(text, self.phrase, confidence, raw, strict)
        if near and not woke and not strict:         # faint, but you said it again: two in a row are no accident
            at, before = self.faint
            woke = now - at <= AGAIN and before + raw >= 0.15
        if near:
            self.faint = (0.0, 0.0) if woke else (now, raw)
        self.heard.append({"text": norm(text), "sure": round(raw, 2), "level": confidence, "at": time.time(),
                           "result": "woke" if woke else "unclear" if near else "other"})
        if not self.wanted or not woke:
            return False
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
                for _ in range(5 if isinstance(e, MicSilent) else 30):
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
        comp = await _within(r.compile_constraints_async(), "load the wake phrase")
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
            except Exception as e:
                self.error = f"a heard phrase could not be handled ({type(e).__name__}: {e})"

        def on_state(_s, args):
            self.states.append((int(args.state), time.time()))
            if int(args.state) in (3, 5):        # SoundStarted, SpeechDetected
                self.sound_at, self.problem = time.time(), ""

        def on_problem(_s, args):
            self.problem = PROBLEMS.get(int(args.problem), "")

        why: list[int] = []

        def on_done(_s, args):
            try:
                why.append(int(args.status))
            except Exception:
                pass
            loop.call_soon_threadsafe(ended.set)

        t1 = sess.add_result_generated(on_result)
        t2 = sess.add_completed(on_done)
        r.add_state_changed(on_state)
        r.add_recognition_quality_degrading(on_problem)
        mic, quiet = Mic(), Silence()
        await _within(sess.start_async(), "open the microphone")
        self.running, self.error = True, ""
        try:
            while not ended.is_set() and self.wanted and phrase == self.phrase and not self._stop.is_set():
                await asyncio.sleep(0.25)
                self.mic = int(r.state)
                silent = quiet.check(mic.read(), time.monotonic())       # Windows goes on "listening" to a dead microphone without a word
                if silent:
                    self.running, self.error = False, silent
                    raise MicSilent(silent)
        finally:
            self.running = False
            for end in (sess.stop_async, sess.cancel_async):      # either can hang for ever when the microphone has died
                if ended.is_set():
                    break
                try:
                    await _within(end(), "stop listening", STOP_WAIT)
                    break
                except Exception:
                    pass
            try:
                sess.remove_result_generated(t1)
                sess.remove_completed(t2)
                r.close()
            except Exception:
                pass
        if ended.is_set() and self.wanted and why and why[0] in ENDED:     # it gave up by itself: say why, then try again
            raise RuntimeError(f"Windows stopped listening: {ENDED[why[0]]}.")


async def _within(op, what: str, wait: float | None = None):
    """Windows' speech calls can wait for ever without an error; then say so instead of looking switched on."""
    try:
        return await asyncio.wait_for(op, START_WAIT if wait is None else wait)
    except asyncio.TimeoutError:
        raise RuntimeError(f"Windows speech did not answer when asked to {what}. Trying again.") from None


def _explain(e: Exception) -> str:
    if isinstance(e, MicSilent):
        return str(e)
    code = (getattr(e, "winerror", 0) or 0) & 0xFFFFFFFF
    if code in (0x80070005, 0x80045508):
        return "Microphone access is blocked. Settings > Privacy & security > Microphone: allow desktop apps."
    if code == 0x80045509:
        return ("Windows speech recognition is switched off. Settings > Privacy & security > Speech: "
                "turn on 'Online speech recognition'.")
    if isinstance(e, ImportError):
        return "Windows speech recognition is not available on this PC."
    return f"The wake word could not start: {e}"
