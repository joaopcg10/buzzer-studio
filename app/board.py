"""The serial link to the ESP32 running firmware/synth.py.

Nothing here blocks except start() and the wait_* helpers, which are only
used while connecting and by the command-line tools.
"""
import time

import serial
from serial.tools import list_ports

REQUIRED_VERSION = 3
CP210X = (0x10C4, 0xEA60)      # USB id of the board's serial chip


class BoardError(Exception):
    """kind is one of: busy, missing, no_synth, old_synth, bad_pins, no_reply"""

    def __init__(self, kind, message):
        Exception.__init__(self, message)
        self.kind = kind


def find_port(preferred=None, ports=None):
    """The serial port to use: the preferred one if present, otherwise the
    first CP210x. None if there is no candidate."""
    if ports is None:
        ports = list_ports.comports()
    names = [p.device for p in ports]
    if preferred:
        return preferred if preferred in names else None
    for p in ports:
        if (p.vid, p.pid) == CP210X:
            return p.device
    return None


def _open(port):
    ser = serial.Serial()
    ser.port = port
    ser.baudrate = 115200
    ser.timeout = 0          # reads never block
    ser.write_timeout = 2
    ser.dtr = False          # keep the auto-reset lines idle so opening
    ser.rts = False          # the port does not restart the board
    try:
        ser.open()
    except serial.SerialException as e:
        text = str(e)
        if "PermissionError" in text or "Access is denied" in text:
            raise BoardError("busy", "{} is in use by another program".format(port))
        raise BoardError("missing", "cannot open {}: {}".format(port, text))
    return ser


def port_is_free(port):
    """Open and close the port without sending anything"""
    try:
        _open(port).close()
        return True
    except BoardError:
        return False


class Board:
    # Rough time the board needs per command. Used only to pace bursts: the
    # board's serial input buffer holds about 250 bytes and anything beyond
    # that is lost, so never let more than ~20 ms of work queue up there.
    _COST = 0.0012
    _COST_ALL_VOICES = 0.005     # commands that restart every sounding note
    _MAX_BACKLOG = 0.020

    def __init__(self, port):
        self.port = port
        self.ser = _open(port)
        self._rx = b""
        self._busy_until = 0.0
        self._held = []          # lines read ahead by wait_line
        self.voices = 0
        self.version = 0
        self.errors = []         # "E ..." lines the synth printed
        self.stopped = False     # the synth has exited on the board

    # --- starting --------------------------------------------------------

    def start(self, pins=None):
        """Interrupt whatever the board is running, start the synth and set
        the pins. Returns the number of buzzers. Blocks for up to a few
        seconds; raises BoardError."""
        self._start_synth()
        if self.version < REQUIRED_VERSION:
            # A newer synth.py may be on the board with the old one still
            # loaded: a soft reset clears it. Try once.
            self.ser.write(b"\r\x03\x03\x04")
            time.sleep(1.5)
            self._start_synth()
            if self.version < REQUIRED_VERSION:
                raise BoardError("old_synth", "synth.py on the board is version {}, "
                                 "version {} is needed".format(self.version, REQUIRED_VERSION))
        if pins is not None:
            self.set_pins(pins)
        return self.voices

    def _start_synth(self):
        seen = ""
        for _ in range(3):
            # Ctrl+C twice stops a running program, Ctrl+B leaves raw mode
            self.ser.write(b"\r\x03\x03\x02")
            time.sleep(0.4)
            self.ser.reset_input_buffer()
            self._rx = b""
            self.ser.write(b"import synth; synth.run()\r\n")
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                for line in self.poll():
                    seen += line + "\n"
                    if line.startswith("READY"):
                        self._read_ready(line)
                        self.stopped = False
                        self.errors.clear()
                        return
                    if "ImportError" in line:
                        raise BoardError("no_synth", "synth.py is not on the board")
                time.sleep(0.01)
        raise BoardError("no_reply", "the board did not answer. Last output:\n" + seen[-300:])

    def _read_ready(self, line):
        parts = line.split()
        self.voices = int(parts[1])
        self.version = int(parts[2]) if len(parts) > 2 else 1

    def set_pins(self, pins, timeout=2.0):
        """Tell the synth which pins to use and wait for its answer"""
        self.poll()
        self.errors.clear()
        self.send(["K " + " ".join(str(p) for p in pins)])
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for line in self.poll():
                if line.startswith("READY"):
                    self._read_ready(line)
                    return self.voices
                if line.startswith("E pins"):
                    raise BoardError("bad_pins", line[2:])
            time.sleep(0.005)
        raise BoardError("no_reply", "no answer to the pin change")

    # --- talking ---------------------------------------------------------

    def send(self, lines):
        """Write command lines. Sleeps only if a burst would overrun the
        board's input buffer, which normal playing never does."""
        if not lines:
            return
        now = time.perf_counter()
        backlog = self._busy_until - now
        if backlog > self._MAX_BACKLOG:
            time.sleep(backlog - self._MAX_BACKLOG)
            now = time.perf_counter()
        cost = 0.0
        for line in lines:
            cost += self._COST_ALL_VOICES if line[0] in "BRDXKW" else self._COST
        if cost > self._MAX_BACKLOG and len(lines) > 1:
            # Too much for one write: split it and pace the halves
            half = len(lines) // 2
            self.send(lines[:half])
            self.send(lines[half:])
            return
        self._busy_until = max(self._busy_until, now) + cost
        self.ser.write(("\n".join(lines) + "\n").encode())

    def poll(self):
        """Complete lines the board has printed since the last call. Never
        blocks. Error lines and a stopped synth are also noted on self."""
        n = self.ser.in_waiting
        if not n:
            return []
        self._rx += self.ser.read(n)
        *raw, self._rx = self._rx.split(b"\n")
        lines = [l.decode(errors="replace").strip() for l in raw if l.strip()]
        for line in lines:
            if line.startswith("E ") or "Error" in line:
                self.errors.append(line)
            elif line == "STOPPED":
                self.stopped = True
        return lines

    def wait_line(self, prefix, timeout=2.0):
        """Block until a line starting with prefix arrives; returns it.
        Lines that arrived after it are kept for the next wait_line."""
        deadline = time.monotonic() + timeout
        while True:
            for i, line in enumerate(self._held):
                if line.startswith(prefix):
                    del self._held[:i + 1]
                    return line
            self._held.clear()
            if time.monotonic() > deadline:
                raise BoardError("no_reply", "no '{}' line from the board".format(prefix))
            self._held = self.poll()
            if not self._held:
                time.sleep(0.001)

    def state(self, timeout=2.0):
        """Ask for the voice state and wait: (note per voice, Hz per voice)"""
        self.send(["?"])
        line = self.wait_line("S ", timeout)
        notes, freqs = line[2:].split("/")
        return [int(x) for x in notes.split()], [int(x) for x in freqs.split()]

    def widths(self, timeout=2.0):
        """Pulse width of each voice now, in tenths of a percent"""
        self.send(["Y"])
        return [int(x) for x in self.wait_line("Y ", timeout)[2:].split()]

    def pins(self, timeout=2.0):
        self.send(["I"])
        return [int(x) for x in self.wait_line("I ", timeout)[2:].split()]

    def close(self, silence=True):
        try:
            if silence:
                self.ser.write(b"X\n")
                self.ser.flush()
        except (serial.SerialException, OSError):
            pass
        try:
            self.ser.close()
        except (serial.SerialException, OSError):
            pass
