"""Patches: the sound of the buzzers and how keys are shared between them.

A patch has two halves. The sound half (pulse width, velocity, attack, LFO)
is sent to the board once as a W line and the board does the moving. The
voice half (mode, unison, detune, chord) is carried out here: the Allocator
turns the keyboard's note lines into lines that address single buzzers.
"""

# name: (lowest, highest, default). Widths in percent, times in ms, rate in Hz
RANGES = {
    "width": (1, 50, 50),            # pulse width a held note settles at
    "velocity": (0, 100, 0),         # how far a soft key narrows the pulse, %
    "attack_width": (1, 50, 50),     # width a note starts at
    "attack_ms": (0, 3000, 0),       # time to reach "width"; 0 = no attack
    "lfo_depth": (0, 25, 0),         # width sweep each way; 0 = no LFO
    "lfo_rate": (0.1, 20, 5),
    "lfo_delay": (0, 3000, 0),
    "unison": (2, 8, 3),             # buzzers per note in unison mode
    "detune": (0, 50, 8),            # cents between the buzzers of one note
}
MODES = ("poly", "mono", "unison", "duo", "chord")
CHORDS = {
    "octave": (0, 12),
    "fifth": (0, 7),
    "major": (0, 4, 7),
    "minor": (0, 3, 7),
    "sus4": (0, 5, 7),
    "seventh": (0, 4, 7, 10),
}
DEFAULT = dict({k: v[2] for k, v in RANGES.items()},
               name="Square", mode="poly", legato=True, chord="major")


def _preset(name, **changes):
    return dict(DEFAULT, name=name, **changes)


PRESETS = [
    _preset("Square"),
    _preset("Bright", width=25),
    _preset("Thin", width=12, velocity=60),
    _preset("Pluck", width=10, attack_width=50, attack_ms=140, velocity=40),
    _preset("Swell", width=45, attack_width=3, attack_ms=600),
    _preset("Strings", width=30, lfo_depth=18, lfo_rate=1.2, mode="duo", detune=6),
    _preset("Wobble", width=28, lfo_depth=20, lfo_rate=6),
    _preset("Fat lead", width=30, lfo_depth=10, lfo_rate=0.7, mode="unison",
            unison=3, detune=10),
    _preset("Mono bass", width=20, attack_width=45, attack_ms=90, mode="mono"),
    _preset("Power", width=25, mode="chord", chord="fifth"),
    _preset("Organ", width=40, mode="chord", chord="octave", lfo_depth=6,
            lfo_rate=5.5, lfo_delay=300),
]


def clean(values, base=None):
    """A complete, valid patch from a dict that may hold anything: unknown
    keys are dropped, numbers are brought into range. Starts from base."""
    patch = dict(base or DEFAULT)
    if not isinstance(values, dict):
        return patch
    for key, (low, high, _) in RANGES.items():
        value = values.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            value = min(max(value, low), high)
            patch[key] = round(value, 1) if key == "lfo_rate" else int(round(value))
    if values.get("mode") in MODES:
        patch["mode"] = values["mode"]
    if values.get("chord") in CHORDS:
        patch["chord"] = values["chord"]
    if isinstance(values.get("legato"), bool):
        patch["legato"] = values["legato"]
    if isinstance(values.get("name"), str) and values["name"].strip():
        patch["name"] = values["name"].strip()[:40]
    return patch


def preset(name):
    for p in PRESETS:
        if p["name"] == name:
            return dict(p)
    return None


def sound_line(patch):
    """The W line that gives the board this patch's sound"""
    return "W {} {} {} {} {} {} {}".format(
        int(patch["width"] * 10), int(patch["velocity"]),
        int(patch["attack_width"] * 10) if patch["attack_ms"] else 0,
        int(patch["attack_ms"]), int(patch["lfo_depth"] * 10),
        max(1, int(round(patch["lfo_rate"] * 10))), int(patch["lfo_delay"]))


def note_hz(note):
    return 440 * 2 ** ((note - 69) / 12)


class Allocator:
    """Shares the buzzers between the keys that are down.

    Each key gets a group of buzzers: one in poly and mono mode, several
    detuned ones in unison and duo mode, one per chord note in chord mode.
    Poly, duo and chord mode play as many keys as there are whole groups
    and then take over the key held longest. Mono and unison mode play one
    key: the newest, falling back to the previous one when it is released.

    Input is the note lines the Translator produces ("N note velocity",
    "F note", "P 0|1", "X"); anything else is passed through.
    """

    def __init__(self, buzzers, patch):
        self.buzzers = max(1, buzzers)
        self.patch = patch
        mode = patch["mode"]
        self.mono = mode in ("mono", "unison")
        if mode == "unison":
            steps = [(0, k) for k in range(patch["unison"])]
        elif mode == "duo":
            steps = [(0, 0), (0, 1)]
        elif mode == "chord":
            steps = [(semi, 0) for semi in CHORDS[patch["chord"]]]
        else:
            steps = [(0, 0)]
        self.steps = steps[:self.buzzers]        # (semitones, detune index)
        size = len(self.steps)
        self.detuned = size if mode in ("unison", "duo") else 1
        self.slots = 1 if self.mono else self.buzzers // size
        self.slot_note = [None] * self.slots     # note sounding in each slot
        self.slot_time = [0] * self.slots
        self.slot_free = [False] * self.slots    # key up, held by the pedal
        self.stack = []                          # mono: (note, velocity) held
        self.pedal = False
        self.clock = 0

    # --- what the page shows ---------------------------------------------

    def voice_notes(self):
        """MIDI note sounding on each buzzer, or None"""
        out = [None] * self.buzzers
        for slot, note in enumerate(self.slot_note):
            if note is not None:
                for k, (semi, _) in enumerate(self.steps):
                    out[slot * len(self.steps) + k] = min(note + semi, 127)
        return out

    def describe(self):
        """One sentence on what the mode does with this many buzzers"""
        size, n = len(self.steps), self.buzzers
        mode = self.patch["mode"]
        if mode == "mono":
            return "One note at a time, on one buzzer."
        if mode == "unison":
            return "One note at a time, on {} buzzers.".format(size)
        many = "{} note{} at once".format(self.slots, "" if self.slots == 1 else "s")
        if mode == "poly":
            return "Up to {}. A further note replaces the one held longest.".format(many)
        what = "two buzzers" if mode == "duo" else "a {}-note chord".format(size)
        return "Each key plays {}: {} on {} buzzers.".format(what, many, n)

    # --- lines -----------------------------------------------------------

    def _on(self, slot, note, velocity):
        """Lines that sound a note on the buzzers of a slot. Velocity 0
        moves the pitch without restarting the note."""
        lines = []
        size = len(self.steps)
        for k, (semi, index) in enumerate(self.steps):
            pitch = min(note + semi, 127)
            offset = 0
            if self.detuned > 1 and self.patch["detune"]:
                # Spread the buzzers evenly around the pitch. The board
                # makes whole Hz only, so low notes get at least 1 Hz each:
                # that is what makes them beat.
                hz = note_hz(pitch)
                step = max(hz * (2 ** (self.patch["detune"] / 1200) - 1), 1.0)
                offset = int(round((index - (self.detuned - 1) / 2) * step))
            line = "O {} {} {}".format(slot * size + k, pitch * 100, velocity)
            lines.append(line + (" {}".format(offset) if offset else ""))
        return lines

    def _off(self, slot):
        size = len(self.steps)
        self.slot_note[slot] = None
        self.slot_free[slot] = False
        return ["T {} 0".format(slot * size + k) for k in range(size)]

    def feed(self, line):
        """Lines for the board in answer to one line from the Translator"""
        parts = line.split()
        kind = parts[0]
        if kind == "N":
            return self._note_on(int(parts[1]), int(parts[2]))
        if kind == "F":
            return self._note_off(int(parts[1]))
        if kind == "P":
            return self._pedal(parts[1] != "0")
        if kind == "X":
            self.reset()
        return [line]

    def reset(self):
        self.slot_note = [None] * self.slots
        self.slot_free = [False] * self.slots
        self.stack = []
        self.pedal = False

    def _note_on(self, note, velocity):
        self.clock += 1
        if self.mono:
            self.stack = [e for e in self.stack if e[0] != note] + [(note, velocity)]
            # Legato: a key pressed while another is down glides over to
            # the new pitch without starting the note again
            tied = self.patch["legato"] and self.slot_note[0] is not None \
                and not self.slot_free[0]
            self.slot_note[0] = note
            self.slot_free[0] = False
            return self._on(0, note, 0 if tied else velocity)
        notes = self.slot_note
        if note in notes:                        # same key again
            slot = notes.index(note)
        elif None in notes:
            slot = notes.index(None)
        else:                                    # all busy: a pedal-held one,
            slot = min(range(self.slots),        # else the oldest
                       key=lambda s: (not self.slot_free[s], self.slot_time[s]))
        notes[slot] = note
        self.slot_time[slot] = self.clock
        self.slot_free[slot] = False
        return self._on(slot, note, velocity)

    def _note_off(self, note):
        if self.mono:
            was_top = bool(self.stack) and self.stack[-1][0] == note
            self.stack = [e for e in self.stack if e[0] != note]
            if not was_top or self.slot_note[0] is None:
                return []
            if self.stack:                       # back to the key still down
                back, velocity = self.stack[-1]
                self.slot_note[0] = back
                return self._on(0, back, 0 if self.patch["legato"] else velocity)
            if self.pedal:
                self.slot_free[0] = True
                return []
            return self._off(0)
        if note not in self.slot_note:
            return []
        slot = self.slot_note.index(note)
        if self.pedal:
            self.slot_free[slot] = True
            return []
        return self._off(slot)

    def _pedal(self, down):
        self.pedal = down
        lines = []
        if not down:
            for slot in range(self.slots):
                if self.slot_free[slot]:
                    lines += self._off(slot)
        return lines
