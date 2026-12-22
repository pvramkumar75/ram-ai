"""Is the microphone really sending sound? Reads Windows' level meter and mute switch. Read only: nothing is recorded or changed."""
from __future__ import annotations

from ctypes import POINTER, c_float, c_int, c_uint, c_void_p


def default_device():
    """The default microphone (IMMDevice). Raises when there is none."""
    from comtypes import CLSCTX_ALL, COMMETHOD, GUID, HRESULT, CoCreateInstance, IUnknown

    def m(name, *args):
        return COMMETHOD([], HRESULT, name, *args)

    class Device(IUnknown):          # IMMDevice
        _iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
        _methods_ = [m("Activate", (["in"], POINTER(GUID)), (["in"], c_int), (["in"], c_void_p), (["out"], POINTER(POINTER(IUnknown))))]

    class Devices(IUnknown):         # IMMDeviceEnumerator
        _iid_ = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
        _methods_ = [m("EnumAudioEndpoints", (["in"], c_int), (["in"], c_int), (["out"], POINTER(c_void_p))),
                     m("GetDefaultAudioEndpoint", (["in"], c_int), (["in"], c_int), (["out"], POINTER(POINTER(Device))))]

    return CoCreateInstance(GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}"), Devices, CLSCTX_ALL).GetDefaultAudioEndpoint(1, 0)


def _open():
    from comtypes import CLSCTX_ALL, COMMETHOD, GUID, HRESULT, IUnknown

    def m(name, *args):
        return COMMETHOD([], HRESULT, name, *args)

    class Meter(IUnknown):           # IAudioMeterInformation
        _iid_ = GUID("{C02216F6-8C67-4B5B-9D00-D008E73E0064}")
        _methods_ = [m("GetPeakValue", (["out"], POINTER(c_float)))]

    class Volume(IUnknown):          # IAudioEndpointVolume: every method up to GetMute, in Windows' order (a wrong order calls a setter!)
        _iid_ = GUID("{5CDF2C82-841E-4546-9722-0CF74078229A}")
        _methods_ = [m("RegisterControlChangeNotify", (["in"], c_void_p)), m("UnregisterControlChangeNotify", (["in"], c_void_p)),
                     m("GetChannelCount", (["out"], POINTER(c_uint))), m("SetMasterVolumeLevel", (["in"], c_float), (["in"], c_void_p)),
                     m("SetMasterVolumeLevelScalar", (["in"], c_float), (["in"], c_void_p)), m("GetMasterVolumeLevel", (["out"], POINTER(c_float))),
                     m("GetMasterVolumeLevelScalar", (["out"], POINTER(c_float))),
                     m("SetChannelVolumeLevel", (["in"], c_uint), (["in"], c_float), (["in"], c_void_p)),
                     m("SetChannelVolumeLevelScalar", (["in"], c_uint), (["in"], c_float), (["in"], c_void_p)),
                     m("GetChannelVolumeLevel", (["in"], c_uint), (["out"], POINTER(c_float))),
                     m("GetChannelVolumeLevelScalar", (["in"], c_uint), (["out"], POINTER(c_float))),
                     m("SetMute", (["in"], c_int), (["in"], c_void_p)), m("GetMute", (["out"], POINTER(c_int)))]

    dev = default_device()
    return [dev.Activate(i._iid_, CLSCTX_ALL, None).QueryInterface(i) for i in (Meter, Volume)]


class Mic:
    """The default microphone, for one thread. read() -> (peak 0..1, muted), or None when Windows does not say."""

    def __init__(self):
        self.parts = None

    def read(self) -> tuple[float, bool] | None:
        try:
            if self.parts is None:
                import comtypes

                try:
                    comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
                except OSError:
                    pass             # this thread already uses COM another way
                self.parts = _open()
            return float(self.parts[0].GetPeakValue()), bool(self.parts[1].GetMute())
        except Exception:
            self.parts = None        # unplugged or changed: look again next time
            return None


class Silence:
    """Tells a dead microphone from a quiet room: a live one always shows a little noise, a dead one exactly zero."""

    def __init__(self, limit: float = 8.0):
        self.limit, self.since = limit, None

    def check(self, reading: tuple[float, bool] | None, now: float) -> str:
        if reading is None or reading[0] > 0:
            self.since = None
            return ""
        self.since = now if self.since is None else self.since
        if now - self.since < self.limit:
            return ""
        return "The microphone is muted. Unmute it (a key on the keyboard, or Windows Settings > System > Sound)." if reading[1] \
            else "No sound at all comes from the microphone. Reconnecting to it."
