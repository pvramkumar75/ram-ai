"""Wake word: say "Hey RAM AI" and hands-free voice switches on, as if you had pressed Ctrl+Alt+H.

RAM AI opens the microphone once and keeps it (ear.py), cuts out short stretches of speech and gives those to Windows'
built-in recogniser inside this process: nothing is sent anywhere and no extra package or licence key is needed. The
recogniser maps every sound to the nearest phrase on its list, so the list also holds words that sound alike ("relax",
"election", ...); only a confident match on the wake phrase itself counts. A PC without that recogniser uses Windows'
speech service instead (_session), which opens the microphone by itself.

It is off until switched on in Settings (the microphone is never on unasked). While hands-free voice is on, what it hears
does not count."""
from __future__ import annotations

import asyncio
import re
import threading
import time
from collections import deque

from . import ear
from .mic import Mic, Silence

DEFAULT_PHRASE = "hey ram ai"
# Everyday words a list recognizer can snap to instead of the wake phrase.
DECOYS = ["hello", "hi", "hey", "okay", "yes", "no", "thank you", "right", "good morning", "how are you", "ram", "hey man",
          "hey there", "what", "really", "come on", "one minute", "hang on", "i am", "today", "tell me", "hey brother"]
# What sounds like the phrase without being it: given these to choose from, the recogniser no longer takes "relax" for "alexa".
# (Everyday openers like "thank you" do harm: in a noisy room everything is taken for them.)
ALIKE = ["excel", "outlook", "email", "relax", "i will relax", "relaxed", "a lecture", "lecture", "election", "elections", "election results",
         "select", "selection", "collect", "collection", "alex", "hi alex", "hey alex", "alexander", "a taxi", "i like a", "axle", "high axle",
         "a legacy", "a letter", "a lesson", "a lot", "at least", "exactly", "electric", "electrical", "alert", "a legal", "complex", "the next",
         "a list", "in excel", "reflex", "flexible", "a left", "annexure", "a desk", "texas", "lexus", "ram", "program", "diagram", "hey man",
         "hey there", "hey brother", "high rate", "hi everyone", "hello everyone", "hello sir", "hi sir", "okay sir"]
# How a name is really said here: the recogniser only knows the American way and took an Indian "Alexa" for "in excel".
# A name listed here is judged by is_call(), measured on some 200 calls and 20 minutes of office talk. Any other name keeps the
# older rule, is_wake(): with the new one "hey ram ai" was not heard at all.
SOUNDS = {"alexa": ["ax l eh k s ax", "ih l eh k s aa", "eh l eh k s aa", "ae l eh k s aa", "ax l eh k s aa"]}
ALSO = {"alexa": [       # what ordinary office talk was taken for it
         "lakshmi", "hi lakshmi", "hey lakshmi", "a lakh", "lakhs", "a lakh extra", "alekhya", "hi alekhya", "lexicon", "the lexicon", "hi alexander",
         "high tension", "i'll ask", "i'll ask her", "let's see", "hi let's", "okay let's", "hey let's", "hey listen", "hi listen", "all extra",
         "axis", "a legal letter", "the elections", "relaxation", "excellent", "an extra", "i like a sample", "i like the"]}
CLEAR, CLEAR_NAME = 0.45, 0.8    # score one hearing needs: with its greeting / the name alone ("only when very clear": 0.1 more)
FAINT = 0.3             # below that a hearing is nothing; from there on, said twice in a row counts
ALONE = 1.75            # seconds of sound (with the quiet around it) that hold the call and nothing else
COOLDOWN = 4.0          # seconds after a wake before another one counts
AGAIN = 8.0             # seconds in which a second faint hearing counts
PROBLEMS = {1: "too much background noise", 2: "no sound from the microphone", 3: "the sound is too loud", 4: "the sound is too quiet",
            5: "the speech is too fast", 6: "the speech is too slow"}      # SpeechRecognitionAudioProblem
START_WAIT = 12.0       # seconds Windows gets to load the phrase, and again to open the microphone
STOP_WAIT = 3.0         # and to let go of it
DRY = 10.0              # an open microphone always delivers something, even silence: nothing for this long means it is gone
LEASE = 45.0            # the window says every 15 s that hands-free is still on; a closed window says nothing
STUCK = ("Windows' sound service is stuck, so no program can use the microphone right now. Press \u201cRestart Windows sound\u201d, "
         "or restart the PC. I start listening again by myself after that.")
GUARD_EVERY, FROZEN = 5.0, 30.0          # how often the guard looks, and how long without a sign of life counts as frozen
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


def taught(phrase: str) -> bool:
    return name_of(phrase) in SOUNDS


def recogniser(phrase: str):
    return ear.Phrases(variants(phrase), ALIKE + ALSO.get(name_of(phrase), []), SOUNDS)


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


def is_call(text: str, phrase: str, confidence: int, raw: float, said_alone: bool, strict: bool = False) -> bool:
    """The same question for a taught name in RAM AI's own listener (ear.py), whose scores can be trusted: most real calls score above 0.45 and
    most talk that only sounds like it below. The name without a greeting must also stand alone: "the lexicon has ..." once woke it."""
    if confidence > 1 or not matches(text, phrase):
        return False
    bare = norm(text) == alone(phrase) != norm(phrase)
    return raw >= (CLEAR_NAME if bare else CLEAR) + (0.1 if strict else 0.0) and (said_alone or not bare)


class MicSilent(RuntimeError):
    """The session runs but the microphone sends nothing."""


class WakeWord:
    """Background listener. on_wake() is called on its own thread."""

    def __init__(self, settings, on_wake, lang: str = "en-IN"):
        self.settings, self.on_wake, self.lang = settings, on_wake, lang
        self._hf_until = 0.0             # the window's hands-free voice is on until then, unless it says so again
        self.own = None                  # True: RAM AI holds the microphone itself; False: Windows' speech service has to do it
        self.opening = False             # waiting for Windows to open the microphone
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
        self._guard: threading.Thread | None = None
        self.turn = 0                    # which listening thread counts; an abandoned one has an older number
        self.beat = time.monotonic()     # the listening thread's last sign of life
        self.silent = 0                  # sessions in a row that ended because the microphone sent nothing
        self.log: deque = deque(maxlen=20)       # when it started, stopped and why, for diagnosis

    # ------------------------------------------------------------------ control
    @property
    def wanted(self) -> bool:
        return bool(self.settings.get("wake_word")) and not self.settings.get("mic_off") and not self.hands_free

    def status(self) -> dict:
        now = time.time()
        return {"heard": [{**h, "ago": round(now - h["at"])} for h in self.heard], "problem": self.problem,
                "mic": self.mic, "states": [(s, round(now - t, 1)) for s, t in self.states],
                "sound_ago": round(now - self.sound_at) if self.sound_at else None, "say": variants(self.phrase)[0], "name": alone(self.phrase),
                "enabled": bool(self.settings.get("wake_word")), "listening": self.running and not self.hands_free, "phrase": self.phrase,
                "own": self.own, "stuck": self.error == STUCK, "mic_off": bool(self.settings.get("mic_off")),
                "error": self.error, "paused_for_hands_free": self.hands_free,
                "log": [(time.strftime("%d %H:%M:%S", time.localtime(t)), w) for t, w in self.log]}

    def note(self, what: str) -> None:
        if not self.log or self.log[-1][1] != what:
            self.log.append((time.time(), what))

    @property
    def phrase(self) -> str:
        return norm(self.settings.get("wake_phrase") or DEFAULT_PHRASE) or DEFAULT_PHRASE

    def start(self) -> None:
        self._stop.clear()
        if not (self._thread and self._thread.is_alive()):
            self._listen()
        if not (self._guard and self._guard.is_alive()):
            self._guard = threading.Thread(target=self._watch, name="ramai-wake-guard", daemon=True)
            self._guard.start()

    def _listen(self) -> None:
        self.turn += 1
        self.beat = time.monotonic()
        self._thread = threading.Thread(target=self._run, args=(self.turn,), name=f"ramai-wake-{self.turn}", daemon=True)
        self._thread.start()

    def _watch(self) -> None:
        """Windows' speech calls can freeze the listening thread itself. Then leave it behind and listen with a new one."""
        late = 0
        while not self._stop.wait(GUARD_EVERY):
            if self.opening and time.monotonic() - self.beat > FROZEN / 2:
                if self.error != STUCK:          # every further try would only hang as well: that one call ends when the service is back
                    self.running, self.error = False, STUCK
                    self.note(STUCK)
                late = 0
                continue
            dead = not (self._thread and self._thread.is_alive())
            late = late + 1 if dead or time.monotonic() - self.beat > FROZEN else 0
            if late >= 2:            # twice in a row: right after the PC wakes from sleep one look is always late
                self.note("the listener froze, started a new one")
                self.running, late = False, 0
                self._listen()

    def stop(self, wait: float = 0.0) -> None:
        """wait: seconds to let Windows close the microphone. A program that just vanishes while listening can leave the
        next one with a microphone that sends nothing."""
        self._stop.set()
        if wait and self._thread and self._thread.is_alive():
            self._thread.join(wait)

    @property
    def hands_free(self) -> bool:
        return time.monotonic() < self._hf_until

    def set_hands_free(self, on: bool) -> None:
        self._hf_until = time.monotonic() + LEASE if on else 0.0

    def fire(self, text: str, confidence: int, raw: float, said_alone: bool | None = None) -> bool:
        """Called for each recognised phrase. True when it woke RAM AI. said_alone: was that all that was said, with a pause after it?
        (None: not a taught name, or Windows' speech service is listening, which does not tell and scores differently.)"""
        if not norm(text):
            return False             # Windows heard speech but nothing on the list
        now, strict = time.monotonic(), bool(self.settings.get("wake_strict"))
        near = confidence <= 2 and matches(text, self.phrase)
        if said_alone is None:
            woke = is_wake(text, self.phrase, confidence, raw, strict)
        else:
            woke = is_call(text, self.phrase, confidence, raw, said_alone, strict)
            near = near and (woke or said_alone and raw >= FAINT)        # in the middle of a sentence it was not meant for RAM AI
        if near and not woke and not strict:         # faint, but you said it again: two in a row are no accident
            at, before = self.faint
            woke = now - at <= AGAIN and before + raw >= (0.15 if said_alone is None else 2 * FAINT)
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
    def _mine(self, turn: int) -> bool:
        if turn != self.turn or self._stop.is_set():
            return False
        self.beat = time.monotonic()
        return True

    def _run(self, turn: int) -> None:
        while self._mine(turn):
            if not self.wanted:
                self.running = False
                time.sleep(0.5)
                continue
            try:
                if self.own is None:
                    self.own = ear.available()
                if self.own:
                    self._hold(turn)
                else:
                    asyncio.run(self._session(turn))
                if turn != self.turn:
                    return
                self.error = ""
                self.note("stopped listening")
            except Exception as e:  # mic busy, recognizer missing, privacy switch: report it and try again later
                if turn != self.turn:
                    return
                self.running = False
                self.error = _explain(e)
                self.note(self.error + _where(e))
                self.silent = self.silent + 1 if isinstance(e, MicSilent) else 0
                for _ in range(min(60, 15 * max(1, self.silent)) if self.own else 1 if self.silent else 15):
                    if not self._mine(turn) or not self.wanted:
                        break
                    time.sleep(1)

    def _hold(self, turn: int) -> None:
        """Listen with RAM AI's own hold on the microphone. It stays open, also while hands-free is on: opening and closing it again
        and again is what upsets sound drivers, and it is shared, so no other program notices."""
        phrase = self.phrase
        words = recogniser(phrase)
        self.opening = True
        try:
            mic = ear.Microphone()
        finally:
            self.opening = False
        try:
            if not self._mine(turn):
                return                           # this call hung for so long that another listener has taken over
            self.running, self.error, self.mic = True, "", 1
            self.note("listening")
            cut, meter = ear.Segments(), Mic()
            last = look = time.monotonic()
            early, seen_rebuilt = None, 0
            while self._mine(turn) and self.settings.get("wake_word") and not self.settings.get("mic_off"):
                time.sleep(0.05)
                data, now = mic.read(), time.monotonic()
                if data:
                    last = now
                elif now - last > DRY:
                    raise MicSilent("The microphone stopped sending sound. Opening it again.")
                if now - look > 5:               # only to say so; a muted microphone needs no reconnecting
                    look, level = now, meter.read()
                    self.problem = "the microphone is muted (a key on the keyboard, or Windows Settings > System > Sound)" if level and level[1] else ""
                if phrase != self.phrase:
                    phrase = self.phrase
                    words, cut, seen_rebuilt = recogniser(phrase), ear.Segments(), 0
                for sound, finished in cut.feed(data):
                    if self.hands_free:
                        continue
                    self.sound_at = time.time()
                    got = words.hear(sound)
                    if words.rebuilt != seen_rebuilt:
                        seen_rebuilt = words.rebuilt
                        self.note("the recogniser was built again (it refused one call)")
                    if finished and early and got and matches(got[0], phrase):
                        early = None             # the same words as a moment ago, now to their end
                        continue
                    early = None
                    known = taught(phrase)
                    if known and got and not finished and norm(got[0]) == alone(phrase):
                        continue                 # the name alone counts only when nothing follows it: wait for the end
                    if got and got[1] <= 1 or got and matches(got[0], phrase):
                        if known:
                            self.fire(got[0], got[1], got[2], finished and len(sound) <= ALONE * ear.RATE * 2)
                        else:
                            self.fire(got[0], got[1], got[2] if got[1] <= 1 else min(got[2], 0.19))      # unsure ones count only when repeated
                        early = None if finished else matches(got[0], phrase) or None
        finally:
            mic.close()
            if turn == self.turn:
                self.running = False

    async def _session(self, turn: int) -> None:
        """Only for a PC without the built-in recogniser: Windows' speech service listens, and opens the microphone by itself."""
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
            if turn != self.turn:
                return               # an abandoned listener that came back to life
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
        # a live microphone always shows some noise; one that is silent by design (noise gate) must not be reconnected all day
        mic, quiet = Mic(), Silence(4.0 if self.silent < 3 else 90.0)
        await _within(sess.start_async(), "open the microphone")
        self.running, self.error = True, ""
        self.note("listening")
        try:
            while not ended.is_set() and self.wanted and phrase == self.phrase and self._mine(turn):
                await asyncio.sleep(0.25)
                self.mic = int(r.state)
                level = mic.read()
                silent = quiet.check(level, time.monotonic())            # Windows goes on "listening" to a dead microphone without a word
                if level and level[0] > 0:
                    self.silent = 0
                if silent:
                    self.running, self.error = False, silent
                    raise MicSilent(silent)
        finally:
            if turn == self.turn:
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
    # not wait_for: it cancels and then waits for the cancel to finish, and a stuck Windows call never finishes it
    job = asyncio.ensure_future(op)
    done, _ = await asyncio.wait({job}, timeout=START_WAIT if wait is None else wait)
    if done:
        return job.result()
    job.add_done_callback(lambda j: j.cancelled() or j.exception())      # left behind: nobody reads its result
    for _ in range(2):               # the first cancel asks Windows to stop, the second gives up waiting for its answer
        job.cancel()
        if (await asyncio.wait({job}, timeout=0.5))[0]:
            break
    raise RuntimeError(f"Windows speech did not answer when asked to {what}. Trying again.")


def _where(e: Exception) -> str:
    """Where in the code it went wrong, for the log only."""
    try:
        import traceback

        f = traceback.extract_tb(e.__traceback__)[-1]
        return f" [{f.filename.rsplit(chr(92), 1)[-1]}:{f.lineno} {f.name}]"
    except Exception:
        return ""


def _explain(e: Exception) -> str:
    if isinstance(e, MicSilent):
        return str(e)
    code = (getattr(e, "winerror", 0) or getattr(e, "hresult", 0) or 0) & 0xFFFFFFFF
    if code == 0x800706CC:           # the sound service came back only halfway: every program's microphone fails like this
        return STUCK
    if code in (0x80070490, 0x88890004):
        return "No microphone found. Connect one, or switch it on in Windows Settings > System > Sound."
    if code == 0x8889000A:
        return "Another program is using the microphone for itself alone. Close that program and I start listening again."
    if code in (0x80070005, 0x80045508):
        return "Microphone access is blocked. Settings > Privacy & security > Microphone: allow desktop apps."
    if code == 0x80045509:
        return ("Windows speech recognition is switched off. Settings > Privacy & security > Speech: "
                "turn on 'Online speech recognition'.")
    if isinstance(e, ImportError):
        return "Windows speech recognition is not available on this PC."
    return f"The wake word could not start: {e}"
