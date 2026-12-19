"""Songs from the music board folder.

The song files are read with the buzzer board player's own loader and
compiler (music_board/player.py), so the format rules exist in one place only. This module is the
only one that imports from that folder. What it adds: packing of the voices
a song uses onto however many buzzers are configured, and a sequencer that
turns a compiled song into synth command lines.
"""
import os
import sys
import threading
import types

FALLBACK_PINS = (18, 19, 21, 25, 32, 33)
MAX_VOICES = 8


class SongError(Exception):
    pass


class _MusicBoard:
    """The modules in the music board folder, imported on the PC"""

    def __init__(self, folder):
        folder = os.path.abspath(folder)
        if not os.path.isfile(os.path.join(folder, "player.py")):
            raise SongError("no player.py in {}".format(folder))
        sys.dont_write_bytecode = True       # leave no __pycache__ there
        if "machine" not in sys.modules:     # board-only module: stand-in
            machine = types.ModuleType("machine")
            machine.Pin = machine.PWM = object
            sys.modules["machine"] = machine
        if folder not in sys.path:
            sys.path.insert(0, folder)
        import config
        import player
        import timings
        if os.path.dirname(os.path.abspath(player.__file__)) != folder:
            raise SongError("another 'player' module is already loaded")
        self.folder = folder
        self.config = config
        self.player = player
        self.timings = timings
        self.music_dir = os.path.join(folder, getattr(config, "MUSIC_DIR", "musics"))


class Song:
    """A compiled song. events are (time_ms, voice, hz) in playing order;
    hz 0 is a note off. Voices are numbered 0..voices-1 with no gaps."""

    def __init__(self, name):
        self.name = name
        self.title = name.replace("_", " ").title()
        self.tempo = 0
        self.length_ms = 0
        self.voices = 0
        self.notes = 0
        self.events = []
        self.warnings = []
        self.error = ""

    def dropped_on(self, buzzers):
        """Notes that cannot be played with this many buzzers"""
        return sum(1 for _, v, hz in self.events if hz and v >= buzzers)

    def info(self, buzzers):
        warnings = list(self.warnings)
        dropped = self.dropped_on(buzzers) if not self.error else 0
        if dropped:
            warnings.append("{} of {} notes left out: the song has {} voices, "
                            "{} buzzers are configured".format(
                                dropped, self.notes, self.voices, buzzers))
        return {"name": self.name, "title": self.title, "tempo": self.tempo,
                "length_ms": self.length_ms, "voices": self.voices,
                "notes": self.notes, "warnings": warnings, "error": self.error}


def _pins_in(song, config_pins):
    """Pins to compile an old-format song against: the music board's own
    pins first, then any other pin the song names, so nothing is skipped."""
    pins = list(config_pins)
    for element in song.get("notes", []):
        for item in (element if isinstance(element, list) else [element]):
            if isinstance(item, dict):
                pin = item.get("pin")
                if isinstance(pin, int) and pin not in pins:
                    pins.append(pin)
    return tuple(pins[:MAX_VOICES])


def compile_file(path, mb):
    """Compile one song file. Raises OSError, ValueError or the music
    board's SongError if it cannot be read."""
    name = os.path.splitext(os.path.basename(path))[0]
    data = mb.player.load_song(path)
    song = Song(name)
    if data.get("title"):
        song.title = str(data["title"])
    song.tempo = data.get("tempo") or mb.config.DEFAULT_TEMPO
    if isinstance(data.get("voices"), list):
        pins = tuple(range(MAX_VOICES))      # only their number matters
    else:
        pins = _pins_in(data, mb.config.BUZZER_PINS)
    timeline, report = mb.player.compile_song(data, mb.timings.Tempo(song.tempo), pins)

    raw = [timeline.event(i) for i in range(len(timeline))]   # (ms, hz, voice)
    # Renumber the voices actually used to 0, 1, 2...
    used = sorted({voice for _, hz, voice in raw if hz})
    renumber = {voice: i for i, voice in enumerate(used)}
    song.events = [(t, renumber[v], hz) for t, hz, v in raw if v in renumber]
    song.voices = len(used)
    song.notes = report["notes"]
    song.length_ms = timeline.length_ms

    if report["unknown_notes"]:
        song.warnings.append("unknown note names played as silence: " +
                             ", ".join(sorted(report["unknown_notes"])))
    if report["unknown_durations"]:
        song.warnings.append("unknown durations played as quarter notes: " +
                             ", ".join(sorted(report["unknown_durations"])))
    if report["bad_pins"]:
        song.warnings.append("{} notes skipped: more than {} different pins".format(
            sum(report["bad_pins"].values()), MAX_VOICES))
    if report["dropped"]:
        song.warnings.append("{} notes left out: two notes on one pin, or more "
                             "than {} voices".format(report["dropped"], MAX_VOICES))
    return song


class Library:
    """The songs folder. Compiled songs are cached until the file changes."""

    def __init__(self, folder):
        self.folder = os.path.abspath(folder)
        self.error = ""
        self._mb = None
        self._cache = {}             # name -> (mtime, size, Song)
        self._lock = threading.Lock()
        try:
            self._mb = _MusicBoard(self.folder)
        except Exception as e:       # missing folder, or a broken import
            self.error = "{}: {}".format(type(e).__name__, e)

    def default_pins(self):
        if self._mb is not None:
            try:
                return tuple(int(p) for p in self._mb.config.BUZZER_PINS)
            except (AttributeError, TypeError, ValueError):
                pass
        return FALLBACK_PINS

    def _names(self):
        if self._mb is None:
            return []
        try:
            files = os.listdir(self._mb.music_dir)
        except OSError:
            return []
        return sorted(f[:-5] for f in files if f.endswith(".json"))

    def get(self, name):
        """The compiled song, or a Song with .error set. None if no file."""
        if self._mb is None or name not in self._names():
            return None
        path = os.path.join(self._mb.music_dir, name + ".json")
        with self._lock:
            try:
                st = os.stat(path)
            except OSError:
                return None
            cached = self._cache.get(name)
            if cached and cached[0] == st.st_mtime and cached[1] == st.st_size:
                return cached[2]
            try:
                song = compile_file(path, self._mb)
            except Exception as e:
                song = Song(name)
                song.error = "{}: {}".format(type(e).__name__, e)
            self._cache[name] = (st.st_mtime, st.st_size, song)
            return song

    def songs(self):
        return [s for s in (self.get(n) for n in self._names()) if s is not None]


class Sequencer:
    """Walks a song's events. The caller owns the clock: it asks which
    command lines are due at a position and when the next ones are."""

    # A note-off this close before the same buzzer's next note is not sent
    # when the pitch changes: the new note replaces the old one anyway, and
    # halving the traffic keeps dense songs on time. Repeated notes of the
    # same pitch keep their note-off, so they stay separate.
    MERGE_GAP_MS = 12

    def __init__(self, song, buzzers):
        events = [e for e in song.events if e[1] < buzzers]
        following = {}               # voice -> the event after this one
        keep = [True] * len(events)
        for i in range(len(events) - 1, -1, -1):
            t, voice, hz = events[i]
            nxt = following.get(voice)
            if hz == 0 and nxt and nxt[2] and nxt[0] - t <= self.MERGE_GAP_MS:
                before = next((e[2] for e in reversed(events[:i]) if e[1] == voice), 0)
                keep[i] = before == nxt[2]
            following[voice] = events[i]
        self.events = [e for e, k in zip(events, keep) if k]
        self.length_ms = song.length_ms
        self.voice_hz = [0] * buzzers
        self.index = 0

    def next_ms(self):
        """Time of the next event, or None when there are none left"""
        if self.index < len(self.events):
            return self.events[self.index][0]
        return None

    def due(self, position_ms):
        """Command lines for every event up to position_ms"""
        lines = []
        events = self.events
        i = self.index
        while i < len(events) and events[i][0] <= position_ms:
            _, voice, hz = events[i]
            self.voice_hz[voice] = hz
            lines.append("T {} {}".format(voice, hz))
            i += 1
        self.index = i
        return lines

    def finished(self, position_ms):
        return self.index >= len(self.events) and position_ms >= self.length_ms

    def seek(self, position_ms):
        """Move to a position. Returns the lines that restart the notes
        sounding there (after an all-off)."""
        self.index = 0
        self.voice_hz = [0] * len(self.voice_hz)
        self.due(position_ms - 1)
        return self.sounding()

    def sounding(self):
        return ["T {} {}".format(v, hz) for v, hz in enumerate(self.voice_hz) if hz]
