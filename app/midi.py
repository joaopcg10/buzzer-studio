"""MIDI input through the Windows multimedia API (no extra packages), and
the translation of MIDI messages into synth command lines."""
import ctypes
from ctypes import wintypes

_winmm = ctypes.WinDLL("winmm")
_MIM_DATA = 0x3C3
_CALLBACK_FUNCTION = 0x30000
_MIDIINPROC = ctypes.WINFUNCTYPE(
    None, ctypes.c_void_p, ctypes.c_uint,
    ctypes.c_size_t, ctypes.c_size_t, ctypes.c_size_t)

_winmm.midiInOpen.argtypes = [
    ctypes.POINTER(ctypes.c_void_p), ctypes.c_uint, _MIDIINPROC,
    ctypes.c_size_t, ctypes.c_uint]
for _name in ("midiInStart", "midiInStop", "midiInReset", "midiInClose"):
    getattr(_winmm, _name).argtypes = [ctypes.c_void_p]


class _MidiInCaps(ctypes.Structure):
    _fields_ = [("wMid", wintypes.WORD), ("wPid", wintypes.WORD),
                ("vDriverVersion", wintypes.UINT),
                ("szPname", wintypes.WCHAR * 32),
                ("dwSupport", wintypes.DWORD)]


def input_names():
    """Names of the MIDI inputs, indexed by device number. Returns at once;
    the list can be empty for a moment while the Windows MIDI service
    starts. Device numbers change when a device is added or removed."""
    names = []
    for i in range(_winmm.midiInGetNumDevs()):
        caps = _MidiInCaps()
        ok = _winmm.midiInGetDevCapsW(i, ctypes.byref(caps), ctypes.sizeof(caps)) == 0
        names.append(caps.szPname if ok else "")
    return names


def find_input(names, wanted):
    """Device number of the first input whose name contains wanted"""
    for i, name in enumerate(names):
        if name and wanted.lower() in name.lower():
            return i
    return None


class MidiIn:
    """An open MIDI input. sink(status, data1, data2) is called for every
    message, on a thread owned by Windows: it must only hand the message on."""

    def __init__(self, device, sink):
        self._sink = sink
        self._proc = _MIDIINPROC(self._on_message)   # keep a reference
        self._handle = ctypes.c_void_p()
        err = _winmm.midiInOpen(ctypes.byref(self._handle), device,
                                self._proc, 0, _CALLBACK_FUNCTION)
        if err:
            raise OSError("cannot open MIDI input {} (error {})".format(device, err))
        _winmm.midiInStart(self._handle)

    def _on_message(self, handle, msg, instance, param1, param2):
        if msg == _MIM_DATA:
            self._sink(param1 & 0xFF, (param1 >> 8) & 0xFF, (param1 >> 16) & 0xFF)

    def close(self):
        """Safe to call when the device has already been unplugged"""
        if self._handle:
            handle, self._handle = self._handle, ctypes.c_void_p()
            _winmm.midiInStop(handle)
            _winmm.midiInReset(handle)
            _winmm.midiInClose(handle)


class Translator:
    """Turns MIDI messages into the text commands synth.py understands"""

    def __init__(self, transpose=0, min_note=0, ignore_channels=(10,)):
        self.transpose = transpose
        self.min_note = min_note
        self.ignore = set(ignore_channels)
        self.sounding = {}       # (channel, key) -> note sent to the board

    def _map_note(self, note):
        n = note + self.transpose
        while n < self.min_note:
            n += 12
        while n > 127:
            n -= 12
        return n if n >= 0 else None

    def translate(self, status, d1, d2):
        kind = status & 0xF0
        channel = (status & 0x0F) + 1
        if status >= 0xF0 or channel in self.ignore:
            return []

        if kind == 0x90 and d2 > 0:
            out = []
            key = (channel, d1)
            old = self.sounding.pop(key, None)
            sent = self._map_note(d1)
            if sent is None:
                return out
            if old is not None and old != sent and old not in self.sounding.values():
                out.append("F {}".format(old))
            self.sounding[key] = sent
            out.append("N {} {}".format(sent, d2))
            return out

        if kind == 0x80 or kind == 0x90:
            sent = self.sounding.pop((channel, d1), None)
            if sent is None or sent in self.sounding.values():
                return []
            return ["F {}".format(sent)]

        if kind == 0xE0:
            return ["B {}".format(((d2 << 7) | d1) - 8192)]

        if kind == 0xB0:
            if d1 == 64:
                return ["P {}".format(1 if d2 >= 64 else 0)]
            if d1 in (120, 123):
                self.sounding.clear()
                return ["X"]
        return []
