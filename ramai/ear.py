"""RAM AI's own hold on the microphone, for the wake phrase.

Windows' speech service opens and closes the microphone by itself, and some laptop sound drivers stall when that happens often (20 Dec:
the wake phrase went deaf every few minutes and the Windows Audio service hung). So RAM AI opens the microphone ONCE, shares it with
every other program, asks for the plain signal without the driver's effects, and keeps it. Sound stays in this process' memory for a
few seconds at most; nothing is stored or sent."""
from __future__ import annotations

import math
import time
from array import array
from collections import deque
from ctypes import POINTER, Structure, byref, c_int, c_longlong, c_ubyte, c_uint, c_ulonglong, c_ushort, c_void_p, cast, sizeof, string_at

RATE = 16000
FRAME = 320                  # 20 ms


class _Format(Structure):
    _pack_ = 1
    _fields_ = [("tag", c_ushort), ("channels", c_ushort), ("rate", c_uint), ("bytes_per_s", c_uint), ("align", c_ushort),
                ("bits", c_ushort), ("extra", c_ushort)]


class _Properties(Structure):
    _fields_ = [("size", c_uint), ("offload", c_int), ("category", c_int), ("options", c_int)]


SHARED, CONVERT, GOOD_CONVERT, RAW = 0, 0x80000000, 0x08000000, 1


def _client():
    """IAudioClient2 of the default microphone. Every method is declared in Windows' own order (audioclient.h)."""
    import comtypes
    from comtypes import CLSCTX_ALL, COMMETHOD, GUID, HRESULT, IUnknown

    from .mic import default_device

    def m(name, *args):
        return COMMETHOD([], HRESULT, name, *args)

    class Capture(IUnknown):         # IAudioCaptureClient
        _iid_ = GUID("{C8ADBD64-E71E-48A0-A4DE-185C395CD317}")
        _methods_ = [m("GetBuffer", (["in"], POINTER(POINTER(c_ubyte))), (["in"], POINTER(c_uint)), (["in"], POINTER(c_uint)),
                       (["in"], POINTER(c_ulonglong)), (["in"], POINTER(c_ulonglong))),
                     m("ReleaseBuffer", (["in"], c_uint)), m("GetNextPacketSize", (["out"], POINTER(c_uint)))]

    class Client(IUnknown):          # IAudioClient, then IAudioClient2
        _iid_ = GUID("{726778CD-F60A-4EDA-82DE-E47610CD78AA}")
        _methods_ = [m("Initialize", (["in"], c_int), (["in"], c_uint), (["in"], c_longlong), (["in"], c_longlong), (["in"], POINTER(_Format)), (["in"], c_void_p)),
                     m("GetBufferSize", (["out"], POINTER(c_uint))), m("GetStreamLatency", (["out"], POINTER(c_longlong))),
                     m("GetCurrentPadding", (["out"], POINTER(c_uint))), m("IsFormatSupported", (["in"], c_int), (["in"], c_void_p), (["in"], c_void_p)),
                     m("GetMixFormat", (["in"], c_void_p)), m("GetDevicePeriod", (["in"], c_void_p), (["in"], c_void_p)),
                     m("Start"), m("Stop"), m("Reset"), m("SetEventHandle", (["in"], c_void_p)),
                     m("GetService", (["in"], POINTER(GUID)), (["out"], POINTER(POINTER(IUnknown)))),
                     m("IsOffloadCapable", (["in"], c_int), (["in"], c_void_p)), m("SetClientProperties", (["in"], POINTER(_Properties))),
                     m("GetBufferSizeLimits", (["in"], c_void_p), (["in"], c_int), (["in"], c_void_p), (["in"], c_void_p))]

    try:
        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
    except OSError:
        pass
    return default_device().Activate(Client._iid_, CLSCTX_ALL, None).QueryInterface(Client), Capture


class Microphone:
    """16 kHz mono sound from the default microphone, opened once and shared with all other programs."""

    def __init__(self):
        self.raw = True
        fmt = _Format(1, 1, RATE, RATE * 2, 2, 16, 0)
        for self.raw in (True, False):       # plain signal if the driver offers it, else with its effects
            c, Capture = _client()
            try:
                if self.raw:
                    c.SetClientProperties(byref(_Properties(sizeof(_Properties), 0, 0, RAW)))
                c.Initialize(SHARED, CONVERT | GOOD_CONVERT, 10_000_000, 0, byref(fmt), None)
                break
            except Exception:
                if not self.raw:
                    raise
        self.client = c
        self.cap = c.GetService(byref(Capture._iid_)).QueryInterface(Capture)
        c.Start()

    def read(self) -> bytes:
        """What has arrived since the last call. Raises when the microphone was unplugged or the sound service restarted."""
        out = []
        while self.cap.GetNextPacketSize():
            data, n, flags = POINTER(c_ubyte)(), c_uint(), c_uint()
            self.cap.GetBuffer(byref(data), byref(n), byref(flags), None, None)
            out.append(b"\0\0" * n.value if flags.value & 2 else string_at(cast(data, c_void_p), n.value * 2))
            self.cap.ReleaseBuffer(n.value)
        return b"".join(out)

    def close(self) -> None:
        try:
            self.client.Stop()
        except Exception:
            pass
        self.cap = self.client = None


class Segments:
    """Cuts the sound into short stretches of speech. Follows the room: a fan or a quiet microphone only moves the line."""

    PRE, TAIL, SHORT, LONG = 30, 16, 10, 165        # frames of 20 ms: kept before, quiet that ends it, shortest, longest (3 s)
    EARLY = 70                                      # somebody who talks on after the phrase: look at the first 1.4 s already

    def __init__(self):
        self.recent: deque = deque(maxlen=150)       # loudness of the last 3 s
        self.floor, self.count = 30.0, 0             # how loud the room is without speech: the quietest fifth of that
        self.before: deque = deque(maxlen=self.PRE)
        self.now: list[bytes] = []
        self.loud = self.quiet = 0
        self.rest = b""

    def feed(self, data: bytes):
        """Yields (sound, finished). An unfinished stretch is given once, early; the whole one follows when it ends."""
        data = self.rest + data
        n = len(data) // (FRAME * 2) * (FRAME * 2)
        self.rest = data[n:]
        for i in range(0, n, FRAME * 2):
            f = data[i:i + FRAME * 2]
            a = array("h", f)
            e = math.sqrt(sum(x * x for x in a[::4]) / (FRAME // 4))
            self.recent.append(e)
            self.count += 1
            if self.count % 10 == 0:
                self.floor = sorted(self.recent)[len(self.recent) // 5]
            speech = e > self.floor * 1.9 + 12.0
            if not self.now:
                self.before.append(f)
                if not speech:
                    self.loud = 0
                    continue
                self.loud += 1
                if self.loud < 3:    # a click of the mouse is not speech
                    continue
                self.now, self.quiet = list(self.before), 0
                self.before.clear()
                continue
            self.now.append(f)
            self.loud += speech
            self.quiet = 0 if speech else self.quiet + 1
            if self.quiet >= self.TAIL or len(self.now) >= self.LONG:
                if self.loud >= self.SHORT:
                    yield b"".join(self.now), True
                self.now, self.loud = [], 0
            elif len(self.now) == self.PRE + self.EARLY:
                yield b"".join(self.now), False


def louder(pcm: bytes, peak: int = 18000) -> bytes:
    """A far or quiet voice, brought to the loudness the recogniser expects. Around it comes a bit more of the room itself:
    after pure digital silence the recogniser takes the room's own hum for speech."""
    a = array("h", pcm)
    top = max(map(abs, a), default=0)
    if top:
        g = min(peak / top, 60.0)
        a = array("h", [int(x * g) for x in a])
    k = min(len(a), FRAME * 6)
    head, tail = a[:k], a[-k:]
    return (head + head[::-1] + a + tail[::-1] + tail).tobytes()


def available() -> bool:
    """Is Windows' built-in English recogniser installed?"""
    try:
        Phrases(["hello"], [])
        return True
    except Exception:
        return False


class Phrases:
    """Windows' own recogniser, run inside this process on one short stretch of sound at a time (about 50 ms each). It only knows
    the phrases it is given; everything else comes back as nothing."""

    def __init__(self, phrases: list[str], others: list[str], sounds: dict[str, list[str]] | None = None):
        """sounds: other ways a word of the phrases is said (in Windows' phonemes for US English)."""
        import pythoncom
        import win32com.client as w

        self.phrases, self.others, self.sounds, self.rebuilt = phrases, others, sounds or {}, 0

        pythoncom.CoInitialize()
        self.pump, self.w = pythoncom.PumpWaitingMessages, w
        self.got: list = []
        self.done = False
        me = self

        class Events:
            def OnRecognition(self, _n, _pos, _type, res):
                me._take(res, 0)

            def OnFalseRecognition(self, _n, _pos, res):
                me._take(res, 2)

            def OnEndStream(self, *_a):
                me.done = True

        self.rec = w.Dispatch("SAPI.SpInprocRecognizer")
        for name in ("AdaptationOn", "PersistedBackgroundAdaptation"):       # no learning from what it hears: it drifts towards the
            try:                                                             # room's noise, and Windows keeps that for next time
                self.rec.SetPropertyNumber(name, 0)
            except Exception:
                pass
        self.ctx = self.rec.CreateRecoContext()
        self.events = w.WithEvents(self.ctx, Events)
        self.grammar = self.ctx.CreateGrammar()
        rule = self.grammar.Rules.Add("wake", 1 | 32, 0)         # top level, may change later
        self.on = False
        more = rule.AddState()
        more.AddSpecialTransition(None, 1)                       # anything said after the phrase ("hi alexa, what is ...")
        for p in dict.fromkeys(phrases):
            rule.InitialState.AddWordTransition(None, p)
            rule.InitialState.AddWordTransition(more, p)
            before, _, last = p.rpartition(" ")
            if last in self.sounds:
                at = rule.InitialState
                if before:
                    at = rule.AddState()
                    rule.InitialState.AddWordTransition(at, before)
                for s in self.sounds[last]:
                    for then in (None, more):
                        at.AddWordTransition(then, f"/{last}/{last}/{s};", "", 1)       # 1: a word with its pronunciation
        for p in dict.fromkeys(others):
            rule.InitialState.AddWordTransition(None, p)
            rule.InitialState.AddWordTransition(more, p)
        self.grammar.Rules.Commit()

    def _take(self, res, worse: int) -> None:
        try:
            p = self.w.Dispatch(res).PhraseInfo
            words = [p.Elements.Item(i) for i in range(p.Elements.Count)]
            words = [x for x in words if x.DisplayText and x.DisplayText != "..."]
            if words:
                text = " ".join(x.DisplayText for x in words)
                self.got.append((text, max(1 - int(p.Rule.Confidence), worse), min(float(x.EngineConfidence) for x in words)))
        except Exception:
            pass

    def hear(self, pcm: bytes, limit: float = 3.0) -> tuple[str, int, float] | None:
        """(text, 0 sure / 1 fair / 2 unsure, score 0..1) of the best match, or None. A call that Windows' recogniser refuses
        (seen once on 20 Dec: 'Member not found') is answered by building the recogniser again, not by giving up the microphone."""
        try:
            return self._hear(pcm, limit)
        except Exception:
            rebuilt = self.rebuilt + 1
            self.__init__(self.phrases, self.others, self.sounds)
            self.rebuilt = rebuilt
            return self._hear(pcm, limit)

    def _hear(self, pcm: bytes, limit: float) -> tuple[str, int, float] | None:
        st = self.w.Dispatch("SAPI.SpMemoryStream")
        st.Format.Type = 18                                      # 16 kHz, 16 bit, mono
        st.SetData(louder(pcm))
        self.got, self.done = [], False
        if self.on:
            self.grammar.CmdSetRuleState("wake", 0)
        self.rec.AudioInputStream = st
        self.grammar.CmdSetRuleState("wake", 1)
        self.on = True
        end = time.monotonic() + limit
        while not self.done and time.monotonic() < end:
            self.pump()
            time.sleep(0.005)
        self.pump()
        return min(self.got, key=lambda g: (g[1], -g[2]), default=None)
