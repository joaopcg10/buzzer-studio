# player.py - ESP32 buzzer player
#
# A song is turned into a timeline of note-on / note-off events when it is
# loaded, and the timeline is played against the millisecond clock, so the
# tempo does not drift. The buzzers themselves are driven by voices.py.
#
# Song file formats (JSON):
#   1. A list of elements. Each element is a note, or a list of notes that
#      start together. An element lasts as long as its longest note.
#        [{"pin": 18, "note": "E5", "duration": "quarter"}, ...]
#   2. An object with settings and the same list under "notes":
#        {"title": "...", "tempo": 140, "channels": 4, "notes": [...]}
#   3. An object with independent voice lines under "voices". Each line is a
#      list of notes played one after another on its own buzzer, so one line
#      can hold a long note while another plays short ones. No pins needed:
#        {"tempo": 120, "voices": [[{"note": "G5", "duration": "q"}, ...], ...]}
import gc
import json
import os
import time

import config
from notes import get_note, is_rest
from timings import Tempo, duration_beats, is_known_duration
from voices import VoicePool


class SongError(Exception):
    """The song data is not in a format the player understands"""


def parse_song(data):
    """Normalise parsed JSON into a dict with a 'notes' or 'voices' key"""
    if isinstance(data, list):
        return {"notes": data}
    if isinstance(data, dict):
        if isinstance(data.get("voices"), list) or isinstance(data.get("notes"), list):
            return data
    raise SongError("song must be a list of notes, or an object with 'notes' or 'voices'")


def load_song(filepath):
    """Read a song file. Raises OSError if it does not exist."""
    with open(filepath, "r") as f:
        data = json.load(f)
    return parse_song(data)


def list_songs():
    """Names (without .json) of the songs in the music folder"""
    try:
        return sorted(f[:-5] for f in os.listdir(config.MUSIC_DIR) if f.endswith(".json"))
    except OSError:
        return []


def _count(table, key):
    table[key] = table.get(key, 0) + 1


# A timeline event is packed into one small integer so that a long song costs
# 4 bytes per event instead of a tuple each:
#   bits 11-29  time in ms        (up to 8 min 44 s)
#   bits  3-10  index into freqs  (0 = note off, up to 255 different notes)
#   bits  0-2   voice             (up to 8 buzzers)
# Sorting the integers orders them by time, with note-offs first.
_TIME_SHIFT = 11
_MAX_TIME_MS = 1 << 19
_MAX_FREQS = 256
_MAX_VOICES = 8


class Timeline:
    """A compiled song: note-on / note-off events in playing order"""

    def __init__(self, events, freqs, length_ms):
        self.events = events        # packed integers, sorted
        self.freqs = freqs          # freqs[0] is 0 (note off)
        self.length_ms = length_ms

    def __len__(self):
        return len(self.events)

    def event(self, i):
        """Event number i as (time_ms, freq, voice); freq 0 means note off"""
        e = self.events[i]
        return e >> _TIME_SHIFT, self.freqs[(e >> 3) & 0xFF], e & 7


def make_timeline(events, length_ms=None):
    """Build a Timeline from (time_ms, freq, voice) tuples"""
    freqs = [0]
    index = {0: 0}
    packed = []
    last = 0
    for when, freq, voice in events:
        if freq not in index:
            if len(freqs) >= _MAX_FREQS:
                raise SongError("more than {} different notes".format(_MAX_FREQS - 1))
            index[freq] = len(freqs)
            freqs.append(freq)
        if when >= _MAX_TIME_MS:
            raise SongError("song is longer than {} seconds".format(_MAX_TIME_MS // 1000))
        if voice >= _MAX_VOICES:
            raise SongError("more than {} voices".format(_MAX_VOICES))
        packed.append((when << _TIME_SHIFT) | (index[freq] << 3) | voice)
        if when > last:
            last = when
    packed.sort()
    return Timeline(packed, freqs, last if length_ms is None else length_ms)


def compile_song(song, tempo, pins, channels=None, arpeggio=False):
    """Turn a song into a timeline.

    Returns (timeline, report). The report counts what will be played and
    what had to be left out.
    """
    n_pins = len(pins)
    if n_pins > _MAX_VOICES:
        raise SongError("more than {} buzzers configured".format(_MAX_VOICES))
    if channels is None or channels > n_pins:
        channels = n_pins
    if channels < 1:
        channels = 1
    ms_per_beat = tempo.ms_per_beat
    gap_ms = config.NOTE_GAP_MS
    events = []
    freqs = [0]
    freq_index = {}
    report = {
        "notes": 0,                # notes that will sound
        "unknown_notes": {},       # name -> count (played as silence)
        "unknown_durations": {},   # name -> count (played as quarter notes)
        "bad_pins": {},            # pin -> count (no buzzer configured there)
        "dropped": 0,              # notes left out: channel limit or pin already in use
        "ignored": "",             # setting that does not apply to this song
    }

    def add_note(voice, freq, start_beats, length_beats):
        on = int(start_beats * ms_per_beat + 0.5)
        off = int((start_beats + length_beats) * ms_per_beat + 0.5)
        if off >= _MAX_TIME_MS:
            raise SongError("song is longer than {} seconds".format(_MAX_TIME_MS // 1000))
        gap = min(gap_ms, (off - on) // 4)
        index = freq_index.get(freq)
        if index is None:
            if len(freqs) >= _MAX_FREQS:
                raise SongError("more than {} different notes".format(_MAX_FREQS - 1))
            index = len(freqs)
            freq_index[freq] = index
            freqs.append(freq)
        events.append((on << _TIME_SHIFT) | (index << 3) | voice)
        events.append(((off - gap) << _TIME_SHIFT) | voice)
        report["notes"] += 1

    def read_note(item):
        """Returns (freq, beats). freq is 0 for rests and unknown names."""
        if not isinstance(item, dict):
            raise SongError("each note must be an object, got: {}".format(item))
        duration = item.get("duration", "quarter")
        if not is_known_duration(duration):
            _count(report["unknown_durations"], str(duration))
        beats = duration_beats(duration)
        name = item.get("note", "REST")
        if is_rest(name):
            return 0, beats
        freq = get_note(name)
        if not freq or freq >= config.MAX_FREQ:
            _count(report["unknown_notes"], str(name))
            return 0, beats
        return freq, beats

    total_beats = 0

    if isinstance(song.get("voices"), list):
        if arpeggio:
            report["ignored"] = "arpeggio mode does not apply to songs written as voices"
        for index, line in enumerate(song["voices"]):
            beat = 0
            for item in line:
                freq, beats = read_note(item)
                if freq:
                    if index < channels:
                        add_note(index, freq, beat, beats)
                    else:
                        report["dropped"] += 1
                beat += beats
            if beat > total_beats:
                total_beats = beat
    else:
        pin_index = {}
        for i, p in enumerate(pins):
            pin_index[p] = i
        beat = 0
        for element in song["notes"]:
            items = element if isinstance(element, list) else [element]
            longest = 0
            sounding = []
            used = []
            for item in items:
                freq, beats = read_note(item)
                if beats > longest:
                    longest = beats
                if not freq:
                    continue
                pin = item.get("pin", pins[0])
                voice = pin_index.get(pin)
                if voice is None:
                    _count(report["bad_pins"], pin)
                elif voice in used or len(sounding) >= channels:
                    report["dropped"] += 1
                else:
                    used.append(voice)
                    sounding.append((voice, freq, beats))
            if arpeggio and len(sounding) > 1:
                # Play the notes one after another, sharing the element's time
                step = longest / len(sounding)
                for i, (voice, freq, beats) in enumerate(sounding):
                    add_note(voice, freq, beat + i * step, step)
            else:
                for voice, freq, beats in sounding:
                    add_note(voice, freq, beat, beats)
            beat += longest
        total_beats = beat

    length_ms = int(total_beats * ms_per_beat + 0.5)
    if length_ms >= _MAX_TIME_MS:
        raise SongError("song is longer than {} seconds".format(_MAX_TIME_MS // 1000))
    events.sort()
    return Timeline(events, freqs, length_ms), report


def print_report(report):
    """Print whatever in the song could not be played as written"""
    if report["unknown_notes"]:
        print("Warning: unknown note names played as silence:", report["unknown_notes"])
    if report["unknown_durations"]:
        print("Warning: unknown durations played as quarter notes:", report["unknown_durations"])
    if report["bad_pins"]:
        print("Warning: notes skipped, no buzzer configured on pin:", report["bad_pins"])
    if report["dropped"]:
        print("Warning: {} notes left out (channel limit, or two notes on one pin)".format(
            report["dropped"]))
    if report["ignored"]:
        print("Note:", report["ignored"])


class Sequencer:
    """Plays a timeline without blocking: call update() regularly."""

    def __init__(self, pool):
        self.pool = pool
        self.timeline = None
        self.pos = 0
        self.playing = False
        self._t0 = 0

    def start(self, timeline, lead_in_ms=100):
        self.timeline = timeline
        self.pos = 0
        self._t0 = time.ticks_add(time.ticks_ms(), lead_in_ms)
        self.playing = len(timeline) > 0

    def elapsed_ms(self):
        """Milliseconds since the song's first beat (negative during lead-in)"""
        return time.ticks_diff(time.ticks_ms(), self._t0)

    def update(self):
        """Fire every event that is due. Returns the milliseconds until the
        next event, or None when the timeline has finished."""
        if not self.playing:
            return None
        events = self.timeline.events
        freqs = self.timeline.freqs
        count = len(events)
        now = self.elapsed_ms()
        pool = self.pool
        while self.pos < count:
            e = events[self.pos]
            when = e >> _TIME_SHIFT
            if when > now:
                return when - now
            index = (e >> 3) & 0xFF
            if index:
                pool.note_on(e & 7, freqs[index])
            else:
                pool.note_off(e & 7)
            self.pos += 1
        self.playing = False
        return None

    def stop(self):
        self.playing = False
        self.pool.all_off()


class BuzzerPlayer:
    """Loads songs and plays them on the configured buzzers"""

    def __init__(self, default_tempo=None, max_channels=None, pins=None, arpeggio=False):
        self.default_tempo = default_tempo or config.DEFAULT_TEMPO
        self.tempo = Tempo(self.default_tempo)
        self.pool = VoicePool(pins)
        self.sequencer = Sequencer(self.pool)
        self.max_channels = max_channels
        self.arpeggio = arpeggio

    def cleanup(self):
        """Silence everything and release the PWM hardware"""
        self.sequencer.stop()
        self.pool.deinit()
        gc.collect()

    def update_channels(self, max_channels):
        """Change the maximum number of notes played at once"""
        self.max_channels = max_channels

    def prepare(self, song):
        """Compile a song at the current tempo. Returns (timeline, report)."""
        return compile_song(song, self.tempo, self.pool.pins,
                            self.max_channels, self.arpeggio)

    def play_timeline(self, timeline):
        """Play a compiled timeline and return when the song is over"""
        seq = self.sequencer
        total = len(timeline)
        length_ms = timeline.length_ms
        next_mark = 1
        gc.collect()
        seq.start(timeline)
        try:
            while True:
                wait = seq.update()
                if wait is None:
                    break
                if total >= 80 and seq.pos * 4 >= total * next_mark:
                    print("Progress: {}%".format(next_mark * 25))
                    next_mark += 1
                time.sleep_ms(wait if wait < 20 else 20)
            # Let trailing rests finish so the song has its full length
            remaining = length_ms - seq.elapsed_ms()
            if remaining > 0:
                time.sleep_ms(remaining)
        finally:
            seq.stop()

    def play_data(self, data, tempo=None):
        """Play parsed song data (a list or dict, as stored in the JSON files)"""
        song = parse_song(data)
        self.tempo.set_bpm(tempo or song.get("tempo") or self.default_tempo)
        timeline, report = self.prepare(song)
        song = None
        data = None
        gc.collect()
        print_report(report)
        print("Playing {} notes, {:.1f} s at {} BPM".format(
            report["notes"], timeline.length_ms / 1000, self.tempo.bpm))
        self.play_timeline(timeline)
        print("Song finished!")

    def play_song(self, filepath, tempo=None):
        """Play a song file. tempo overrides the one stored in the file.
        Raises OSError if the file does not exist."""
        print("Loading song...")
        gc.collect()
        self.play_data(load_song(filepath), tempo)


class SequentialBuzzerPlayer(BuzzerPlayer):
    """Plays chords as fast arpeggios, one buzzer sounding at a time"""

    def __init__(self, default_tempo=None, max_channels=None, pins=None):
        BuzzerPlayer.__init__(self, default_tempo, max_channels, pins, arpeggio=True)


def _ask_int(prompt, default, low, high):
    text = input(prompt).strip()
    if not text:
        return default
    try:
        value = int(text)
    except ValueError:
        print("Not a number, using {}".format(default))
        return default
    if value < low or value > high:
        value = min(max(value, low), high)
        print("Out of range, using {}".format(value))
    return value


def _print_songs():
    songs = list_songs()
    if songs:
        print("\nAvailable songs:")
        for name in songs:
            print("  - " + name)
    else:
        print("No songs found in '{}'".format(config.MUSIC_DIR))


def main_loop():
    """Interactive player: asks for a song and its settings, then plays it"""
    print("=" * 40)
    print("ESP32 Buzzer Player")
    print("Buzzers on pins:", config.BUZZER_PINS)
    print("=" * 40)

    n_pins = len(config.BUZZER_PINS)
    player = BuzzerPlayer()
    try:
        while True:
            gc.collect()
            name = input("\nSong name ('list' to see them, 'quit' to exit): ").strip()
            if not name:
                continue
            if name.lower() == "quit":
                print("Goodbye!")
                break
            if name.lower() == "list":
                _print_songs()
                continue
            if name.endswith(".json"):
                name = name[:-5]
            path = "{}/{}.json".format(config.MUSIC_DIR, name)

            try:
                song = load_song(path)
            except OSError:
                print("Error: '{}' not found!".format(path))
                _print_songs()
                continue
            except (ValueError, SongError) as e:
                print("Error: '{}' is not a valid song: {}".format(path, e))
                continue

            if song.get("title"):
                print("Title:", song["title"])
            song_tempo = song.get("tempo") or config.DEFAULT_TEMPO
            tempo = _ask_int("BPM (Enter for {}): ".format(song_tempo), song_tempo, 20, 600)
            arpeggio = False
            if "voices" not in song:
                mode = input("Mode - (1) Chords [default] or (2) Arpeggio: ").strip()
                arpeggio = mode == "2"
            song_channels = min(song.get("channels") or n_pins, n_pins)
            channels = _ask_int(
                "Notes at once (1-{}, Enter for {}): ".format(n_pins, song_channels),
                song_channels, 1, n_pins)

            player.arpeggio = arpeggio
            player.update_channels(channels)
            print("-" * 40)
            try:
                player.play_data(song, tempo)
            except KeyboardInterrupt:
                print("\nStopped.")
            except SongError as e:
                print("Error:", e)
            song = None
            print("=" * 40)
    finally:
        player.cleanup()


# Run the player
if __name__ == "__main__":
    try:
        main_loop()
    except KeyboardInterrupt:
        print("\nExiting...")
    print("Cleanup complete")
