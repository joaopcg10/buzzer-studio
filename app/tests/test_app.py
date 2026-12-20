"""Desktop tests: no board, no keyboard, no sound.

    python -m unittest discover -s app/tests -t .
"""
import json
import os
import threading
import time
import unittest
import urllib.error
import urllib.request

from app import controls, patches, pins
from app.board import BoardError
from app.engine import Engine, EngineError
from app.midi import Translator
from app.server import Server
from app.settings import DEFAULTS
from app.songs import Library, Sequencer, Song

MUSIC_BOARD = DEFAULTS["music_board"]
CP210X = [("COM9", 0x10C4, 0xEA60)]


class FakeSettings:
    def __init__(self, **values):
        self.values = dict(DEFAULTS, **values)

    def __getitem__(self, key):
        return self.values[key]

    def set(self, key, value):
        self.values[key] = value


class FakeBoard:
    """Stands in for app.board.Board and records what is sent"""
    fail_open = None            # a BoardError kind to raise on open
    instances = []

    def __init__(self, port):
        if FakeBoard.fail_open:
            raise BoardError(FakeBoard.fail_open, "cannot open")
        self.port = port
        self.sent = []          # (perf_counter, line)
        self.errors = []
        self.stopped = False
        self.closed = None
        self.fail_send = False
        self._replies = []
        FakeBoard.instances.append(self)

    def start(self, pins=None):
        self.pins = list(pins)
        return len(self.pins)

    def set_pins(self, pins):
        if 39 in pins:
            raise BoardError("bad_pins", "pins: refused")
        self.pins = list(pins)
        self.sent.append((time.perf_counter(), "K " + " ".join(map(str, pins))))
        return len(pins)

    def send(self, lines):
        if self.fail_send:
            raise OSError("unplugged")
        now = time.perf_counter()
        for line in lines:
            self.sent.append((now, line))
            if line == "?":
                self._replies.append("S -1 / 0")

    def poll(self):
        out, self._replies = self._replies, []
        return out

    def close(self, silence=True):
        self.closed = "silenced" if silence else "closed"

    def lines(self):
        """What was sent, without the sound settings"""
        return [line for _, line in self.sent if not line.startswith("W ")]

    def sounds(self):
        return [line for _, line in self.sent if line.startswith("W ")]


def make_engine(**settings):
    FakeBoard.fail_open = None
    FakeBoard.instances = []
    engine = Engine(FakeSettings(**settings), Library(MUSIC_BOARD),
                    board_factory=FakeBoard, midi_factory=lambda i, sink: FakeMidi(),
                    probe=lambda port: True)
    engine.start()
    return engine


class FakeMidi:
    def close(self):
        pass


def settle(engine):
    """Wait until the engine has handled everything queued so far"""
    engine.call("mode", mode=engine.mode)


class PinRules(unittest.TestCase):
    def test_default_pins_are_fine(self):
        self.assertEqual(pins.validate([18, 19, 21, 25, 32, 33]), ([], []))

    def test_refusals(self):
        for bad in ([], [0], [1], [3], [6], [11], [20], [24], [28], [31], [34], [39],
                    [40], [-1], [18, 18], ["18"], [True], list(range(12, 20)) + [21]):
            errors, _ = pins.validate(bad)
            self.assertTrue(errors, bad)

    def test_boot_pins_warn_only(self):
        errors, warnings = pins.validate([2, 5, 12, 15])
        self.assertEqual(errors, [])
        self.assertEqual(len(warnings), 4)

    def test_eight_allowed(self):
        self.assertEqual(pins.validate([18, 19, 21, 25, 32, 33, 26, 27])[0], [])


class Songs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.library = Library(MUSIC_BOARD)

    def test_default_pins_come_from_the_music_board(self):
        self.assertEqual(self.library.default_pins(), (18, 19, 21, 25, 32, 33))

    def test_every_song_compiles(self):
        songs = self.library.songs()
        self.assertGreaterEqual(len(songs), 1)
        for song in songs:
            self.assertEqual(song.error, "", song.name)
            self.assertGreater(song.notes, 0, song.name)
            used = {v for _, v, hz in song.events if hz}
            self.assertEqual(used, set(range(song.voices)), song.name)

    def test_voices_are_packed(self):
        # Written for pins 18, 19, 21 and 25
        song = self.library.get("tetris_full")
        self.assertEqual(song.voices, 4)
        self.assertEqual(song.dropped_on(4), 0)
        self.assertGreater(song.dropped_on(3), 0)
        self.assertIn("left out", song.info(3)["warnings"][0])

    def test_missing_and_broken(self):
        self.assertIsNone(self.library.get("no_such_song"))
        self.assertTrue(Library(os.path.join(MUSIC_BOARD, "nowhere")).error)
        self.assertEqual(Library(os.path.join(MUSIC_BOARD, "nowhere")).songs(), [])

    def _song(self, events, length):
        song = Song("t")
        song.events, song.length_ms, song.voices = events, length, 2
        return song

    def test_sequencer_drops_note_off_before_a_different_pitch_only(self):
        song = self._song([(0, 0, 440), (92, 0, 0), (100, 0, 523),      # pitch changes
                           (192, 0, 0), (200, 0, 523),                  # same pitch again
                           (300, 0, 0)], 400)
        seq = Sequencer(song, 2)
        self.assertEqual(seq.events, [(0, 0, 440), (100, 0, 523), (192, 0, 0),
                                      (200, 0, 523), (300, 0, 0)])

    def test_sequencer_walk_and_seek(self):
        song = self._song([(0, 0, 440), (0, 1, 330), (500, 0, 0), (500, 1, 0),
                           (600, 0, 262)], 1000)
        seq = Sequencer(song, 2)
        self.assertEqual(seq.due(0), ["T 0 440", "T 1 330"])
        self.assertEqual(seq.next_ms(), 500)
        self.assertEqual(seq.sounding(), ["T 0 440", "T 1 330"])
        self.assertEqual(seq.due(700), ["T 0 0", "T 1 0", "T 0 262"])
        self.assertFalse(seq.finished(700))
        self.assertTrue(seq.finished(1000))
        self.assertEqual(seq.seek(250), ["T 0 440", "T 1 330"])
        self.assertEqual(Sequencer(song, 1).events, [(0, 0, 440), (500, 0, 0), (600, 0, 262)])


class Translate(unittest.TestCase):
    def test_notes_bend_sustain(self):
        t = Translator(min_note=36)
        self.assertEqual(t.translate(0x90, 60, 100), ["N 60 100"])
        self.assertEqual(t.translate(0x90, 60, 0), ["F 60"])
        self.assertEqual(t.translate(0x90, 20, 90), ["N 44 90"])
        self.assertEqual(t.translate(0x80, 20, 0), ["F 44"])
        self.assertEqual(t.translate(0xE0, 0, 0x40), ["B 0"])
        self.assertEqual(t.translate(0xB0, 64, 127), ["P 1"])
        self.assertEqual(t.translate(0x99, 36, 100), [])        # pads: channel 10


class Patches(unittest.TestCase):
    def alloc(self, buzzers=6, **changes):
        return patches.Allocator(buzzers, patches.clean(changes))

    def play(self, alloc, *lines):
        out = []
        for line in lines:
            out += alloc.feed(line)
        return out

    def test_clean_and_sound_line(self):
        patch = patches.clean({"width": 0, "lfo_rate": 99, "mode": "loud", "chord": 5,
                               "legato": "yes", "attack_ms": 200.4, "extra": 1})
        self.assertEqual((patch["width"], patch["lfo_rate"], patch["mode"], patch["chord"],
                          patch["legato"], patch["attack_ms"]), (1, 20, "poly", "major", True, 200))
        self.assertNotIn("extra", patch)
        self.assertEqual(patches.clean("nonsense"), patches.DEFAULT)
        self.assertEqual(patches.sound_line(patches.DEFAULT), "W 500 0 0 0 0 50 0")
        self.assertEqual(patches.sound_line(patches.preset("Pluck")), "W 100 40 500 140 0 50 0")
        for p in patches.PRESETS:
            self.assertEqual(patches.clean(p), p, p["name"])

    def test_poly_steals_the_oldest_and_honours_the_pedal(self):
        a = self.alloc(3)
        self.assertEqual(self.play(a, "N 60 90", "N 64 90", "N 67 90"),
                         ["O 0 6000 90", "O 1 6400 90", "O 2 6700 90"])
        self.assertEqual(self.play(a, "N 72 90"), ["O 0 7200 90"])
        self.assertEqual(self.play(a, "F 60"), [])                    # was taken over
        self.assertEqual(self.play(a, "P 1", "F 64", "F 67"), [])     # held by the pedal
        self.assertEqual(self.play(a, "N 76 90"), ["O 1 7600 90"])    # a held one goes first
        self.assertEqual(self.play(a, "P 0"), ["T 2 0"])
        self.assertEqual(a.voice_notes(), [72, 76, None])
        self.assertEqual(self.play(a, "B 100", "X"), ["B 100", "X"])
        self.assertEqual(a.voice_notes(), [None, None, None])

    def test_mono_legato_and_fallback(self):
        a = self.alloc(mode="mono")
        self.assertEqual(self.play(a, "N 60 90", "N 64 70"), ["O 0 6000 90", "O 0 6400 0"])
        self.assertEqual(self.play(a, "F 60"), [])                    # not the sounding key
        self.assertEqual(self.play(a, "N 67 80", "F 67"), ["O 0 6700 0", "O 0 6400 0"])
        self.assertEqual(self.play(a, "F 64"), ["T 0 0"])
        a = self.alloc(mode="mono", legato=False)
        self.assertEqual(self.play(a, "N 60 90", "N 64 70", "F 64"),
                         ["O 0 6000 90", "O 0 6400 70", "O 0 6000 90"])

    def test_unison_detune(self):
        a = self.alloc(mode="unison", unison=4, detune=10)
        self.assertEqual(self.play(a, "N 69 100"),
                         ["O 0 6900 100 -4", "O 1 6900 100 -1", "O 2 6900 100 1", "O 3 6900 100 4"])
        self.assertEqual(self.play(a, "F 69"), ["T 0 0", "T 1 0", "T 2 0", "T 3 0"])
        # Low notes: 10 cents is under 1 Hz, so each buzzer gets a whole Hz
        self.assertEqual(self.play(a, "N 36 100")[0], "O 0 3600 100 -2")
        # More buzzers asked for than there are
        a = self.alloc(2, mode="unison", unison=5, detune=0)
        self.assertEqual(self.play(a, "N 69 100"), ["O 0 6900 100", "O 1 6900 100"])

    def test_duo_and_chord(self):
        a = self.alloc(mode="duo", detune=8)
        self.assertEqual(self.play(a, "N 69 100", "N 81 100"),
                         ["O 0 6900 100 -1", "O 1 6900 100 1", "O 2 8100 100 -2", "O 3 8100 100 2"])
        self.assertEqual(a.slots, 3)
        a = self.alloc(mode="chord", chord="minor")
        self.assertEqual(self.play(a, "N 60 100"), ["O 0 6000 100", "O 1 6300 100", "O 2 6700 100"])
        self.assertEqual(a.voice_notes(), [60, 63, 67, None, None, None])
        self.assertEqual(self.play(a, "N 62 100", "N 64 100")[-3:],
                         ["O 0 6400 100", "O 1 6700 100", "O 2 7100 100"])
        self.assertIn("2 notes at once", a.describe())


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.engine = make_engine()
        self.addCleanup(self.engine.stop)

    def connect(self):
        self.engine.devices(CP210X, ["MPK mini 3"])
        settle(self.engine)
        return FakeBoard.instances[-1]

    def test_connects_and_reports(self):
        self.assertEqual(self.engine.snapshot()["board"]["state"], "not_found")
        board = self.connect()
        snap = self.engine.snapshot()
        self.assertEqual(snap["board"]["state"], "connected")
        self.assertEqual(snap["board"]["port"], "COM9")
        self.assertEqual(snap["keyboard"], {"state": "connected", "name": "MPK mini 3",
                                            "wanted": "MPK mini"})
        self.assertEqual(board.pins, [18, 19, 21, 25, 32, 33])

    def test_unplugging_both(self):
        self.connect()
        self.engine.devices([], [])
        settle(self.engine)
        snap = self.engine.snapshot()
        self.assertEqual(snap["board"]["state"], "not_found")
        self.assertEqual(snap["keyboard"]["state"], "not_found")
        self.connect()
        self.assertEqual(self.engine.snapshot()["board"]["state"], "connected")

    def test_busy_port_is_not_grabbed_at_once(self):
        FakeBoard.fail_open = "busy"
        self.engine.devices(CP210X, [])
        settle(self.engine)
        self.assertEqual(self.engine.snapshot()["board"]["state"], "busy")
        FakeBoard.fail_open = None
        for _ in range(4):
            self.engine.devices(CP210X, [])
        settle(self.engine)
        self.assertEqual(self.engine.snapshot()["board"]["state"], "busy")
        self.engine.devices(CP210X, [])
        settle(self.engine)
        self.assertEqual(self.engine.snapshot()["board"]["state"], "connected")

    def test_old_synth_waits_for_reconnect(self):
        FakeBoard.fail_open = "old_synth"
        self.engine.devices(CP210X, [])
        self.engine.devices(CP210X, [])
        settle(self.engine)
        self.assertEqual(self.engine.snapshot()["board"]["state"], "old_synth")
        FakeBoard.fail_open = None
        self.engine.call("board", action="reconnect")
        self.engine.devices(CP210X, [])
        settle(self.engine)
        self.assertEqual(self.engine.snapshot()["board"]["state"], "connected")

    def test_release_is_sticky(self):
        board = self.connect()
        self.engine.call("board", action="release")
        self.assertEqual(board.closed, "closed")
        self.assertTrue(self.engine.settings["released"])
        self.engine.devices(CP210X, [])
        settle(self.engine)
        self.assertEqual(self.engine.snapshot()["board"]["state"], "released")
        self.engine.call("board", action="reconnect")
        self.connect()
        self.assertEqual(self.engine.snapshot()["board"]["state"], "connected")

    def test_free_play(self):
        board = self.connect()
        self.engine.midi_message(0x90, 60, 100)
        self.engine.midi_message(0xE0, 0, 0x60)
        self.engine.midi_message(0xB0, 64, 127)
        settle(self.engine)
        snap = self.engine.snapshot()
        self.assertEqual((snap["held"], snap["bend"], snap["pedal"]), ([60], 4096, True))
        self.assertEqual(snap["voices"], [60, None, None, None, None, None])
        self.engine.midi_message(0x80, 60, 0)
        settle(self.engine)
        # The pedal holds the note until it is let go
        self.assertEqual(board.lines(), ["O 0 6000 100", "B 4096"])
        self.assertEqual(self.engine.snapshot()["held"], [])
        self.engine.midi_message(0xB0, 64, 0)
        settle(self.engine)
        self.assertEqual(board.lines()[-1], "T 0 0")

    def test_patch(self):
        board = self.connect()
        self.assertEqual(board.sounds(), ["W 500 0 0 0 0 50 0"])     # on connecting
        with self.assertRaises(EngineError):
            self.engine.call("patch", preset="Nothing")
        self.engine.midi_message(0x90, 60, 100)
        settle(self.engine)
        # A sound change leaves the held note alone
        patch = self.engine.call("patch", values={"width": 25, "lfo_depth": 10, "lfo_rate": 2})["patch"]
        self.assertEqual((patch["name"], patch["width"]), ("Custom", 25))
        self.assertEqual(board.sent[-1][1], "W 250 0 0 0 100 20 0")
        self.assertEqual(self.engine.snapshot()["held"], [60])
        self.assertEqual(self.engine.settings["patch"]["width"], 25)
        # A voice mode change starts from silence
        self.engine.call("patch", values={"mode": "unison", "unison": 3, "detune": 10})
        self.assertEqual(board.lines()[-1], "X")
        self.assertEqual(self.engine.snapshot()["held"], [])
        self.engine.midi_message(0x90, 69, 100)
        settle(self.engine)
        self.assertEqual(board.lines()[-3:], ["O 0 6900 100 -3", "O 1 6900 100", "O 2 6900 100 3"])
        self.assertEqual(self.engine.snapshot()["voices"], [69, 69, 69, None, None, None])
        # Presets replace everything; out-of-range values are brought in
        self.assertEqual(self.engine.call("patch", preset="Pluck")["patch"]["attack_ms"], 140)
        self.assertEqual(self.engine.call("patch", values={"width": 900})["patch"]["width"], 50)

    def test_patch_is_restored_and_resent(self):
        self.engine.stop()
        self.engine = make_engine(patch={"width": 12, "mode": "mono", "junk": 1})
        board = self.connect()
        self.assertEqual(board.sounds(), ["W 120 0 0 0 0 50 0"])
        self.assertEqual(self.engine.snapshot()["patch"]["mode"], "mono")
        board.stopped = True                  # the synth restarted on the board
        time.sleep(0.2)
        settle(self.engine)
        self.assertEqual(len(board.sounds()), 2)

    def test_knobs_and_pads(self):
        board = self.connect()
        snap = self.engine.snapshot()["controls"]
        self.assertEqual(snap["map"]["width"], "cc:1:70")
        self.assertEqual(snap["map"]["preset:Pluck"], "note:10:39")
        # A knob changes the sound, without touching held notes
        self.engine.midi_message(0x90, 60, 100)
        self.engine.midi_message(0xB0, 70, 0)
        settle(self.engine)
        snap = self.engine.snapshot()
        self.assertEqual((snap["patch"]["width"], snap["patch"]["name"]), (1, "Custom"))
        self.assertEqual(board.sounds()[-1], "W 10 0 0 0 0 50 0")
        self.assertEqual(snap["held"], [60])
        self.assertEqual(snap["controls"]["last"], "cc:1:70=0")
        # A fast sweep reaches the board as a few lines and ends on the last value
        count = len(board.sounds())
        for value in range(1, 128):
            self.engine.midi_message(0xB0, 70, value)
        settle(self.engine)
        time.sleep(0.1)
        settle(self.engine)
        self.assertLess(len(board.sounds()) - count, 12)
        self.assertEqual(board.sounds()[-1], "W 500 0 0 0 0 50 0")
        self.assertNotEqual((self.engine.settings["patch"] or {}).get("width"), 50)
        time.sleep(1.2)
        settle(self.engine)
        self.assertEqual(self.engine.settings["patch"]["width"], 50)     # saved once it stopped
        # Pads: a preset, a voice mode, and nothing reaches the notes
        self.engine.midi_message(0x99, 39, 100)
        self.engine.midi_message(0x89, 39, 0)
        settle(self.engine)
        self.assertEqual(self.engine.snapshot()["patch"]["name"], "Pluck")
        self.engine.midi_message(0x99, 45, 100)
        settle(self.engine)
        self.assertEqual(self.engine.snapshot()["patch"]["mode"], "mono")
        self.assertFalse([l for l in board.lines() if l.startswith("O ") and "6000" not in l])
        # They work in Songs mode too, and the song plays on
        self.engine.call("song", action="play", name="tetris_full")
        self.engine.midi_message(0x99, 36, 100)
        settle(self.engine)
        snap = self.engine.snapshot()
        self.assertEqual((snap["patch"]["name"], snap["song"]["status"]), ("Square", "playing"))

    def test_learn_clear_and_reset(self):
        board = self.connect()
        with self.assertRaises(EngineError):
            self.engine.call("controls", learn="preset:Nothing")
        # A knob target takes a controller only; the pedal is never learned
        self.engine.call("controls", learn="lfo_depth")
        self.engine.midi_message(0x99, 36, 100)
        self.engine.midi_message(0xB0, 64, 127)
        settle(self.engine)
        self.assertEqual(self.engine.snapshot()["controls"]["learning"], "lfo_depth")
        self.assertEqual(self.engine.snapshot()["patch"]["name"], "Square")   # the pad still worked
        self.engine.midi_message(0xB0, 70, 127)      # was the width knob
        settle(self.engine)
        snap = self.engine.snapshot()["controls"]
        self.assertEqual((snap["learning"], snap["map"]["lfo_depth"]), ("", "cc:1:70"))
        self.assertNotIn("width", snap["map"])
        self.assertEqual(self.engine.settings["controls"]["lfo_depth"], "cc:1:70")
        self.engine.midi_message(0xB0, 70, 127)
        settle(self.engine)
        self.assertEqual(self.engine.snapshot()["patch"]["lfo_depth"], 25)
        # A pad in program change mode, and a key of the keyboard
        self.engine.call("controls", learn="mode:duo")
        self.engine.midi_message(0xC9, 3, 0)
        self.engine.call("controls", learn="mode:chord")
        self.engine.midi_message(0x90, 48, 90)
        self.engine.midi_message(0x80, 48, 0)
        settle(self.engine)
        snap = self.engine.snapshot()
        self.assertEqual(snap["controls"]["map"]["mode:duo"], "pc:10:3")
        self.assertEqual(snap["controls"]["map"]["mode:chord"], "note:1:48")
        self.assertEqual(snap["held"], [])
        self.assertFalse([l for l in board.lines() if l.startswith("O ")])
        self.engine.call("controls", clear="mode:duo")
        self.assertNotIn("mode:duo", self.engine.snapshot()["controls"]["map"])
        self.engine.call("controls", learn="mode:duo")
        self.engine.call("controls", learn="")
        self.assertEqual(self.engine.snapshot()["controls"]["learning"], "")
        self.engine.call("controls", reset=True)
        self.assertEqual(self.engine.snapshot()["controls"]["map"], controls.DEFAULT)

    def test_relative_knobs(self):
        self.connect()
        with self.assertRaises(EngineError):
            self.engine.call("controls", knob_mode="sideways")
        self.engine.call("controls", knob_mode="relative")
        for _ in range(3):
            self.engine.midi_message(0xB0, 74, 1)        # LFO depth: small steps add up
        settle(self.engine)
        self.assertEqual(self.engine.snapshot()["patch"]["lfo_depth"], 1)
        for _ in range(70):
            self.engine.midi_message(0xB0, 74, 1)
        settle(self.engine)
        self.assertEqual(self.engine.snapshot()["patch"]["lfo_depth"], 25)
        self.engine.midi_message(0xB0, 74, 127)
        self.engine.midi_message(0xB0, 74, 127)
        self.engine.midi_message(0xB0, 74, 127)
        settle(self.engine)
        self.assertEqual(self.engine.snapshot()["patch"]["lfo_depth"], 24)
        self.engine.call("controls", knob_mode="relative_reversed")
        for _ in range(3):
            self.engine.midi_message(0xB0, 74, 127)
        settle(self.engine)
        self.assertEqual(self.engine.snapshot()["patch"]["lfo_depth"], 25)

    def test_own_presets(self):
        self.connect()
        self.engine.call("patch", values={"width": 7, "mode": "mono"})
        for bad in ("", "  ", "Square", "Custom"):
            with self.assertRaises(EngineError):
                self.engine.call("preset", action="save", name=bad)
        self.assertEqual(self.engine.call("preset", action="save", name=" Reed ")["patch"]["name"], "Reed")
        self.assertEqual(self.engine.snapshot()["own_presets"], ["Reed"])
        self.assertEqual(self.engine.settings["presets"][0]["width"], 7)
        self.engine.call("patch", preset="Square")
        self.engine.call("patch", values={"width": 9})
        self.engine.call("preset", action="save", name="Reed")          # the same name replaces
        self.assertEqual(len(self.engine.settings["presets"]), 1)
        self.engine.call("patch", preset="Square")
        self.assertEqual(self.engine.call("patch", preset="Reed")["patch"]["width"], 9)
        self.assertEqual(self.engine.call("patch", values={"width": 10})["patch"]["name"], "Custom")
        # On a pad, then deleted: the pad is freed
        self.engine.call("controls", learn="preset:Reed")
        self.engine.midi_message(0x99, 60, 100)
        settle(self.engine)
        self.assertEqual(self.engine.snapshot()["patch"]["name"], "Custom")
        self.engine.midi_message(0x99, 60, 100)
        settle(self.engine)
        self.assertEqual(self.engine.snapshot()["patch"]["name"], "Reed")
        self.engine.call("preset", action="delete", name="Reed")
        snap = self.engine.snapshot()
        self.assertEqual((snap["own_presets"], snap["patch"]["name"]), ([], "Custom"))
        self.assertNotIn("preset:Reed", snap["controls"]["map"])
        with self.assertRaises(EngineError):
            self.engine.call("preset", action="delete", name="Reed")

    def test_own_presets_and_controls_are_restored(self):
        self.engine.stop()
        own = dict(patches.DEFAULT, name="Reed", width=9)
        self.engine = make_engine(presets=[own, dict(own, name="Square"), "junk"],
                                  controls={"preset:Reed": "note:10:40", "width": "note:1:5",
                                            "preset:Gone": "cc:1:3", "mode:poly": "cc:1:64",
                                            "detune": "cc:1:300", "mode:mono": "note:10:40"},
                                  knob_mode="relative")
        snap = self.engine.snapshot()
        self.assertEqual(snap["own_presets"], ["Reed"])
        self.assertEqual(snap["controls"]["map"], {"preset:Reed": "note:10:40"})
        self.assertEqual(snap["controls"]["knob_mode"], "relative")

    def test_keyboard_is_ignored_in_songs_mode(self):
        board = self.connect()
        self.engine.call("mode", mode="songs")
        self.engine.midi_message(0x90, 60, 100)
        settle(self.engine)
        self.assertEqual(board.lines(), ["X"])

    def test_song_play_pause_resume_stop(self):
        board = self.connect()
        with self.assertRaises(EngineError):
            self.engine.call("song", action="play", name="no_such_song")
        self.engine.call("song", action="play", name="tetris_full")
        time.sleep(0.6)
        snap = self.engine.snapshot()
        self.assertEqual((snap["mode"], snap["song"]["status"]), ("songs", "playing"))
        self.assertTrue(any(v is not None for v in snap["voices"]))
        self.engine.call("song", action="pause")
        paused_at = self.engine.snapshot()["song"]["pos_ms"]
        count = len(board.sent)
        self.assertEqual(board.lines()[-1], "X")
        time.sleep(0.3)
        self.assertEqual(len(board.sent), count)                # nothing while paused
        self.assertEqual(self.engine.snapshot()["voices"], [None] * 6)
        self.engine.call("song", action="resume")
        self.assertTrue(board.lines()[count].startswith("T "))  # held notes restart
        time.sleep(0.3)
        self.assertGreater(self.engine.snapshot()["song"]["pos_ms"], paused_at + 200)
        self.engine.call("song", action="stop")
        snap = self.engine.snapshot()
        self.assertEqual((snap["song"]["status"], snap["song"]["pos_ms"]), ("stopped", 0))
        self.assertEqual(board.lines()[-1], "X")

    def test_song_events_are_on_time_while_the_page_polls(self):
        """The reason the engine never waits on a queue with a timeout"""
        board = self.connect()
        stop = threading.Event()

        def hammer():
            while not stop.is_set():
                json.dumps(self.engine.snapshot())
                time.sleep(0.01)
        threading.Thread(target=hammer, daemon=True).start()
        self.engine.call("song", action="play", name="tetris_full")
        time.sleep(4)
        stop.set()
        t0 = self.engine._song_t0
        song = self.engine.library.get("tetris_full")
        expected = [t for t, _, _ in Sequencer(song, 6).events]
        sent = [t for t, line in board.sent if line.startswith("T ")]
        late = sorted((sent[i] - t0) * 1000 - expected[i] for i in range(len(sent)))
        self.assertGreater(len(late), 50)
        self.assertGreaterEqual(late[0], 0)                      # never early
        self.assertLess(late[int(len(late) * 0.95)], 3, late[-5:])
        self.assertLess(late[-1], 12, late[-5:])

    def test_pins(self):
        board = self.connect()
        with self.assertRaises(EngineError):
            self.engine.call("pins", pins=[18, 34])
        with self.assertRaises(EngineError):
            self.engine.call("pins", pins=[18, 18])
        self.assertEqual(self.engine.call("pins", pins=[18, 19, 2])["warnings"],
                         ["Pin 2 affects booting and is usually the on-board LED."])
        self.assertEqual(board.pins, [18, 19, 2])
        snap = self.engine.snapshot()
        self.assertEqual((snap["pins"], snap["board"]["buzzers"]), ([18, 19, 2], 3))
        self.assertEqual(self.engine.settings["pins"], [18, 19, 2])
        with self.assertRaises(EngineError):
            self.engine.call("test_pin", pin=33)
        self.engine.call("test_pin", pin=19)
        time.sleep(0.5)
        self.assertEqual(board.lines()[-2:], ["T 1 880", "T 1 0"])

    def test_write_error_means_disconnected(self):
        board = self.connect()
        board.fail_send = True
        self.engine.midi_message(0x90, 60, 100)
        settle(self.engine)
        self.assertEqual(self.engine.snapshot()["board"]["state"], "not_found")

    def test_stop_silences_the_board(self):
        board = self.connect()
        self.engine.stop()
        self.assertEqual(board.closed, "silenced")


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.engine = make_engine()
        self.engine.devices(CP210X, [])
        settle(self.engine)
        self.server = Server(0, self.engine)
        self.url = self.server.url.rstrip("/")
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.engine.stop)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.server.closing.set)

    def request(self, path, body=None, headers=None):
        base = {"Origin": self.url, "Content-Type": "application/json"} if body is not None else {}
        base.update(headers or {})
        req = urllib.request.Request(self.url + path, headers=base,
                                     data=None if body is None else json.dumps(body).encode())
        try:
            with urllib.request.urlopen(req, timeout=5) as res:
                return res.status, res.read()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read()

    def test_page_and_files(self):
        for path in ("/", "/app.css", "/app.js"):
            status, body = self.request(path)
            self.assertEqual(status, 200)
            self.assertGreater(len(body), 500)
        self.assertEqual(self.request("/settings.json")[0], 404)
        self.assertEqual(self.request("/../settings.json")[0], 404)

    def test_songs(self):
        status, body = self.request("/api/songs")
        songs = json.loads(body)["songs"]
        self.assertEqual(status, 200)
        self.assertIn("tetris_full", [s["name"] for s in songs])

    def test_commands(self):
        self.assertEqual(self.request("/api/mode", {"mode": "songs"})[0], 200)
        self.assertEqual(self.engine.snapshot()["mode"], "songs")
        self.assertEqual(self.request("/api/mode", {"mode": "loud"})[0], 409)
        self.assertEqual(self.request("/api/song", {"action": "play", "name": "tetris_full"})[0], 200)
        self.assertEqual(self.engine.snapshot()["song"]["status"], "playing")
        self.assertEqual(self.request("/api/song", {"action": "pause"})[0], 200)
        self.assertEqual(self.request("/api/song", {"action": "stop"})[0], 200)
        status, body = self.request("/api/settings", {"pins": [18, 1]})
        self.assertEqual(status, 409)
        self.assertIn("serial link", json.loads(body)["error"])
        self.assertEqual(self.request("/api/settings", {"pins": [18, 19]})[0], 200)
        self.assertEqual(self.request("/api/test-pin", {"pin": 18})[0], 200)
        status, body = self.request("/api/patch", {"preset": "Strings"})
        self.assertEqual((status, json.loads(body)["patch"]["mode"]), (200, "duo"))
        self.assertEqual(self.request("/api/patch", {"preset": "None"})[0], 409)
        self.assertEqual(self.request("/api/patch", {"values": {"width": 20}})[0], 200)
        self.assertEqual(self.engine.snapshot()["patch"]["name"], "Custom")
        status, body = self.request("/api/patches")
        self.assertEqual(json.loads(body)["presets"][0]["name"], "Square")
        self.assertEqual(json.loads(body)["knobs"][0], "width")
        self.assertEqual(self.request("/api/preset", {"action": "save", "name": "Mine"})[0], 200)
        self.assertEqual(self.request("/api/preset", {"action": "save", "name": "Organ"})[0], 409)
        self.assertEqual(self.request("/api/preset", {"action": "delete", "name": "Mine"})[0], 200)
        self.assertEqual(self.request("/api/controls", {"learn": "width"})[0], 200)
        self.assertEqual(self.engine.snapshot()["controls"]["learning"], "width")
        self.assertEqual(self.request("/api/controls", {"learn": ["x"]})[0], 409)
        self.assertEqual(self.request("/api/controls", {"clear": ["x"]})[0], 409)
        self.assertEqual(self.request("/api/controls", {"reset": True, "knob_mode": "relative"})[0], 200)
        self.assertEqual(self.request("/api/board", {"action": "release"})[0], 200)
        self.assertEqual(self.request("/api/nothing", {})[0], 404)

    def test_other_sites_are_refused(self):
        body = {"mode": "songs"}
        self.assertEqual(self.request("/api/mode", body, {"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.request("/api/mode", body, {"Origin": ""})[0], 403)
        self.assertEqual(self.request("/api/mode", body, {"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.request("/api/songs", headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(self.engine.snapshot()["mode"], "free")

    def test_event_stream(self):
        with urllib.request.urlopen(self.url + "/events", timeout=5) as res:
            first = res.readline().decode()
            self.assertTrue(first.startswith("data: "))
            self.assertEqual(json.loads(first[6:])["board"]["state"], "connected")
            res.readline()
            self.request("/api/mode", {"mode": "songs"})
            second = res.readline().decode()
            self.assertEqual(json.loads(second[6:])["mode"], "songs")

    def test_second_copy_cannot_start(self):
        with self.assertRaises(OSError):
            Server(self.server.server_address[1], self.engine)


if __name__ == "__main__":
    unittest.main()
