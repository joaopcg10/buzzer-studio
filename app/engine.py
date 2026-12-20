"""The engine: one thread that owns the board and decides what it plays.

Everything that reaches the board goes through this thread. Its inputs all
arrive on one queue: MIDI messages from the keyboard, commands from the web
page, and device lists from the watcher. The song clock is checked between
them.

Timing rules (measured on Windows): time.sleep() is accurate to about half
a millisecond, but a timed wait on a queue wakes only every 15.6 ms. So
while a song plays the thread sleeps in short slices and never waits on the
queue with a timeout; when nothing is playing it blocks on the queue, which
an arriving message wakes at once.
"""
import math
import queue
import threading
import time

from . import patches
from . import pins as pin_rules
from .board import Board, BoardError, find_port, port_is_free
from .midi import MidiIn, Translator, find_input, input_names
from .songs import Sequencer

TEST_HZ = 880
TEST_MS = 300
FREE_CHECKS_BEFORE_RECONNECT = 5     # watcher ticks, one per second


class EngineError(Exception):
    """A command from the page that cannot be carried out; str() is shown"""


class _Request:
    def __init__(self, name, args):
        self.name = name
        self.args = args
        self.done = threading.Event()
        self.result = None
        self.error = None


def hz_to_note(hz):
    return int(round(69 + 12 * math.log2(hz / 440))) if hz > 0 else None


class Engine:
    def __init__(self, settings, library, board_factory=Board, midi_factory=MidiIn,
                 probe=port_is_free):
        self.settings = settings
        self.library = library
        self._board_factory = board_factory
        self._midi_factory = midi_factory
        self._probe = probe
        self._q = queue.SimpleQueue()
        self._thread = None

        self.pins = list(settings["pins"] or library.default_pins())
        self.mode = "free"

        # Board
        self.board = None
        self.board_state = "released" if settings["released"] else "not_found"
        self.board_detail = ""
        self.board_port = ""
        self.buzzers = len(self.pins)
        self._port_seen = False
        self._want_connect = False
        self._free_checks = 0
        self._last_poll = 0.0
        self._ping_sent = 0.0
        self._ping_pending = 0

        # Keyboard
        self.midi = None
        self.keyboard_name = ""
        self.translator = Translator(settings["transpose"], settings["min_note"])
        self.held = set()
        self.bend = 0
        self.pedal = False
        self.patch = patches.clean(settings["patch"])
        self.alloc = patches.Allocator(self.buzzers, self.patch)

        # Song
        self.seq = None
        self.song = None
        self.song_status = "stopped"       # stopped | playing | paused
        self._song_t0 = 0.0                # perf_counter at position 0
        self._song_pos = 0.0               # ms, while paused

        self._timers = []                  # (perf_counter, lines)

    # --- called from other threads ---------------------------------------

    def start(self):
        self._thread = threading.Thread(target=self._run, name="engine", daemon=True)
        self._thread.start()

    def stop(self, timeout=5):
        """Silence the board, close everything and end the thread"""
        if self._thread and self._thread.is_alive():
            self._q.put(("quit",))
            self._thread.join(timeout)

    def midi_message(self, status, d1, d2):
        self._q.put(("midi", status, d1, d2))

    def devices(self, ports, midi_names):
        """From the watcher: serial ports as (device, vid, pid) and the
        names of the MIDI inputs"""
        self._q.put(("devices", ports, midi_names))

    def call(self, command, /, timeout=8, **args):
        """Run a command on the engine thread and return its result.
        Raises EngineError with a message for the user."""
        req = _Request(command, args)
        self._q.put(("request", req))
        if not req.done.wait(timeout):
            raise EngineError("The engine did not answer.")
        if req.error:
            raise EngineError(req.error)
        return req.result

    def snapshot(self):
        """Current state for the page. Reads plain attributes only."""
        song = self.song
        seq = self.seq
        if self.song_status == "playing":
            pos = (time.perf_counter() - self._song_t0) * 1000
        else:
            pos = self._song_pos
        return {
            "board": {"state": self.board_state, "detail": self.board_detail,
                      "port": self.board_port, "buzzers": self.buzzers},
            "keyboard": {"state": "connected" if self.midi else "not_found",
                         "name": self.keyboard_name,
                         "wanted": self.settings["keyboard"]},
            "mode": self.mode,
            "pins": list(self.pins),
            "default_pins": list(self.library.default_pins()),
            "held": sorted(self.held),
            "bend": self.bend,
            "pedal": self.pedal,
            "voices": [hz_to_note(hz) for hz in seq.voice_hz]
                      if seq and self.song_status == "playing"
                      else self.alloc.voice_notes() if self.mode == "free"
                      else [None] * len(self.pins),
            "patch": self.patch,
            "free_hint": self.alloc.describe(),
            "song": {"name": song.name if song else "",
                     "title": song.title if song else "",
                     "status": self.song_status,
                     "pos_ms": int(max(0, min(pos, song.length_ms))) if song else 0,
                     "length_ms": song.length_ms if song else 0},
            "library_error": self.library.error,
        }

    # --- the loop --------------------------------------------------------

    def _run(self):
        try:
            while True:
                item = self._next_item()
                if item is not None:
                    if item[0] == "quit":
                        break
                    self._dispatch(item)
                self._tick()
        finally:
            self._shutdown()

    def _next_item(self):
        if self.song_status != "playing":
            wait = 0.25
            if self._timers:
                wait = max(0.0, min(wait, self._timers[0][0] - time.perf_counter()))
            try:
                return self._q.get(timeout=wait) if wait > 0 else self._q.get_nowait()
            except queue.Empty:
                return None
        try:
            return self._q.get_nowait()
        except queue.Empty:
            pass
        nxt = self.seq.next_ms()
        if nxt is None:         # only the song's closing silence is left
            time.sleep(0.002)
            return None
        wait = self._song_t0 + nxt / 1000 - time.perf_counter()
        if wait > 0.002:
            time.sleep(min(wait - 0.0015, 0.002))
        return None             # under 2 ms to go: spin

    def _dispatch(self, item):
        kind = item[0]
        if kind == "midi":
            self._on_midi(item[1], item[2], item[3])
        elif kind == "devices":
            self._on_devices(item[1], item[2])
        elif kind == "request":
            req = item[1]
            try:
                req.result = getattr(self, "_cmd_" + req.name)(**req.args)
            except EngineError as e:
                req.error = str(e)
            except Exception as e:            # a bug: report it, keep running
                req.error = "{}: {}".format(type(e).__name__, e)
            req.done.set()

    def _tick(self):
        now = time.perf_counter()
        if self.song_status == "playing":
            pos = (now - self._song_t0) * 1000
            lines = self.seq.due(pos)
            if lines:
                self._send(lines)
            if self.seq and self.seq.finished(pos):
                self._stop_song()
        while self._timers and self._timers[0][0] <= now:
            self._send(self._timers.pop(0)[1])
        if self.board and now - self._last_poll > 0.05:
            self._last_poll = now
            self._poll_board(now)

    # --- board -----------------------------------------------------------

    def _send(self, lines):
        if not self.board or not lines:
            return
        try:
            self.board.send(lines)
        except Exception as e:                # unplugged, or a write timeout
            self._lose_board("not_found", str(e))

    def _poll_board(self, now):
        board = self.board
        try:
            lines = board.poll()
        except Exception as e:
            self._lose_board("not_found", str(e))
            return
        for line in lines:
            if line.startswith("S "):
                self._ping_pending = 0
        if board.errors:
            self.board_detail = board.errors[-1]
            del board.errors[:]
        if board.stopped:
            # The synth exited on the board (an error, or someone pressed
            # Ctrl+C there). Start it again with our pins.
            self._stop_song()
            try:
                self.buzzers = board.start(self.pins)
                self._after_synth_start()
            except BoardError as e:
                self._lose_board("error", str(e))
            return
        # Ask "are you there?" every 2 s, but not during a song: the reply
        # costs the board a millisecond, and a write error shows unplugging.
        if self.song_status != "playing" and now - self._ping_sent > 2:
            if self._ping_pending >= 2:
                self._lose_board("not_found", "the board stopped answering")
                self._want_connect = True
                return
            self._ping_sent = now
            self._ping_pending += 1
            self._send(["?"])

    def _lose_board(self, state, detail=""):
        if self.board:
            self.board.close(silence=False)
            self.board = None
        self.board_state = state
        self.board_detail = detail
        self._timers = []
        self._stop_song()
        self.translator.sounding.clear()
        self.alloc.reset()

    def _connect(self, port):
        self._want_connect = False
        self._free_checks = 0
        self.board_port = port
        board = None
        try:
            board = self._board_factory(port)
            self.buzzers = board.start(self.pins)
        except BoardError as e:
            if board:
                board.close(silence=False)
            self.board_state = {"busy": "busy", "missing": "not_found",
                                "no_synth": "no_synth",
                                "old_synth": "old_synth"}.get(e.kind, "error")
            self.board_detail = str(e)
            return
        except Exception as e:
            if board:
                board.close(silence=False)
            self.board_state = "error"
            self.board_detail = "{}: {}".format(type(e).__name__, e)
            return
        self.board = board
        self.board_state = "connected"
        self.board_detail = ""
        self._after_synth_start()

    def _after_synth_start(self):
        """A freshly started synth has default settings and no notes"""
        self._ping_pending = 0
        self._ping_sent = time.perf_counter()
        self.translator.sounding.clear()
        self.held.clear()
        self.alloc = patches.Allocator(self.buzzers, self.patch)
        self._send([patches.sound_line(self.patch)])

    def _on_devices(self, ports, midi_names):
        # --- board ---
        port = find_port(self.settings["port"] or None, _Ports(ports))
        if self.board:
            if port != self.board.port:
                self._lose_board("not_found", "")
        elif self.board_state == "released":
            pass
        elif port is None:
            self.board_state = "not_found"
            self.board_detail = ""
            self.board_port = ""
            self._port_seen = False
        else:
            newly = not self._port_seen
            self._port_seen = True
            if newly or self._want_connect:
                self._connect(port)
            elif self.board_state == "busy":
                # Another program has the port. Do not grab it the moment
                # it is free: tools like mpremote reopen it for every
                # command, and starting the synth would interrupt them.
                if self._probe(port):
                    self._free_checks += 1
                    if self._free_checks >= FREE_CHECKS_BEFORE_RECONNECT:
                        self._connect(port)
                else:
                    self._free_checks = 0
            elif self.board_state == "not_found":
                self._connect(port)

        # --- keyboard ---
        index = find_input(midi_names, self.settings["keyboard"])
        if self.midi and index is None:
            self.midi.close()
            self.midi = None
            self.keyboard_name = ""
            self._release_keys()
        elif not self.midi and index is not None:
            try:
                self.midi = self._midi_factory(index, self.midi_message)
                self.keyboard_name = midi_names[index]
            except OSError:
                self.midi = None

    # --- keyboard --------------------------------------------------------

    def _release_keys(self):
        """Forget held keys and silence what they were sounding"""
        if self.held or self.translator.sounding:
            self.held.clear()
            self.translator.sounding.clear()
            self.alloc.reset()
            if self.mode == "free":
                self._send(["X"])
        self.bend = 0
        self.pedal = False

    def _on_midi(self, status, d1, d2):
        if self.mode != "free":
            return
        kind = status & 0xF0
        if (status & 0x0F) + 1 not in self.translator.ignore:
            if kind == 0x90 and d2 > 0:
                self.held.add(d1)
            elif kind in (0x80, 0x90):
                self.held.discard(d1)
            elif kind == 0xE0:
                self.bend = ((d2 << 7) | d1) - 8192
            elif kind == 0xB0 and d1 == 64:
                self.pedal = d2 >= 64
        # The translator knows MIDI; the allocator picks the buzzers
        lines = []
        for line in self.translator.translate(status, d1, d2):
            lines += self.alloc.feed(line)
        self._send(lines)

    # --- songs -----------------------------------------------------------

    def _stop_song(self):
        if self.song_status != "stopped":
            self._send(["X"])
        self.song_status = "stopped"
        self._song_pos = 0.0
        self.seq = None

    # --- commands from the page ------------------------------------------

    def _need_board(self):
        if not self.board:
            raise EngineError("The board is not connected.")

    def _cmd_mode(self, mode):
        if mode not in ("free", "songs"):
            raise EngineError("Unknown mode.")
        if mode != self.mode:
            self._stop_song()
            self._silence_keys()
            self._timers = []
            self.mode = mode
        return {}

    def _cmd_song(self, action, name=""):
        if action == "play":
            self._need_board()
            song = self.library.get(name)
            if song is None:
                raise EngineError("There is no song called '{}'.".format(name))
            if song.error:
                raise EngineError("'{}' cannot be played: {}".format(name, song.error))
            self._cmd_mode("songs")
            self._stop_song()
            self._timers = []
            self._send(["X"])
            self.song = song
            self.seq = Sequencer(song, self.buzzers)
            self._song_t0 = time.perf_counter() + 0.15
            self.song_status = "playing"
        elif action == "pause":
            if self.song_status == "playing":
                self._song_pos = (time.perf_counter() - self._song_t0) * 1000
                self.song_status = "paused"
                self._send(["X"])
        elif action == "resume":
            if self.song_status == "paused":
                self._need_board()
                self._send(self.seq.sounding())
                self._song_t0 = time.perf_counter() - self._song_pos / 1000
                self.song_status = "playing"
        elif action == "stop":
            self._stop_song()
        else:
            raise EngineError("Unknown song action.")
        return {}

    def _cmd_pins(self, pins):
        errors, warnings = pin_rules.validate(pins)
        if errors:
            raise EngineError(" ".join(errors))
        pins = list(pins)
        if pins != self.pins:
            self._stop_song()
            self._timers = []
            self.held.clear()
            self.translator.sounding.clear()
            if self.board:
                try:
                    self.buzzers = self.board.set_pins(pins)
                except BoardError as e:
                    raise EngineError("The board refused these pins: {}".format(e))
            else:
                self.buzzers = len(pins)
            self.alloc = patches.Allocator(self.buzzers, self.patch)
            self.pins = pins
            self.settings.set("pins", pins)
        return {"warnings": warnings}

    def _cmd_patch(self, preset=None, values=None):
        """Choose a preset, or change some values of the current patch"""
        if preset is not None:
            patch = patches.preset(preset)
            if patch is None:
                raise EngineError("There is no preset called '{}'.".format(preset))
        else:
            patch = patches.clean(values, self.patch)
            if patch != self.patch and not (isinstance(values, dict) and "name" in values):
                if patches.preset(patch["name"]) != patch:
                    patch["name"] = "Custom"
        old = self.patch
        self.patch = patch
        if any(patch[k] != old[k] for k in ("mode", "unison", "chord")):
            # The buzzers are shared differently: start from silence
            if self.mode == "free":
                self._silence_keys()
            self.alloc = patches.Allocator(self.buzzers, patch)
        else:
            self.alloc.patch = patch         # detune and legato: from the next note
        self._send([patches.sound_line(patch)])
        self.settings.set("patch", patch)
        return {"patch": patch}

    def _silence_keys(self):
        self.held.clear()
        self.translator.sounding.clear()
        self.alloc.reset()
        self.bend = 0
        self.pedal = False
        self._send(["X"])

    def _cmd_test_pin(self, pin):
        self._need_board()
        if pin not in self.pins:
            raise EngineError("Pin {} is not in use. Apply the pin list first.".format(pin))
        if self.song_status == "playing":
            raise EngineError("Stop the song before testing a pin.")
        voice = self.pins.index(pin)
        self._send(["T {} {}".format(voice, TEST_HZ)])
        self._timers.append((time.perf_counter() + TEST_MS / 1000,
                             ["T {} 0".format(voice)]))
        self._timers.sort()
        return {}

    def _cmd_board(self, action):
        if action == "release":
            self._lose_board("released", "")
            self.settings.set("released", True)
        elif action == "reconnect":
            self.settings.set("released", False)
            if not self.board:
                self.board_state = "not_found"
                self.board_detail = ""
                self._port_seen = False      # connect on the next device list
        else:
            raise EngineError("Unknown board action.")
        return {}

    # --- end -------------------------------------------------------------

    def _shutdown(self):
        self.song_status = "stopped"
        if self.midi:
            self.midi.close()
            self.midi = None
        if self.board:
            self.board.close(silence=True)
            self.board = None


class _Ports(list):
    """(device, vid, pid) tuples shaped like pyserial's port objects"""

    class _Port:
        def __init__(self, device, vid, pid):
            self.device, self.vid, self.pid = device, vid, pid

    def __init__(self, ports):
        list.__init__(self, [self._Port(*p) for p in ports])


class Watcher:
    """Looks for the board's port and the keyboard once a second and tells
    the engine, so the engine itself never waits on device lists."""

    def __init__(self, engine, interval=1.0):
        self.engine = engine
        self.interval = interval
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="watcher", daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _run(self):
        from serial.tools import list_ports
        while not self._stop.is_set():
            try:
                ports = [(p.device, p.vid, p.pid) for p in list_ports.comports()]
                self.engine.devices(ports, input_names())
            except Exception:
                pass
            self._stop.wait(self.interval)
