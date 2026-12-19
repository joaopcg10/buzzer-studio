# synth.py - Live buzzer synth for MicroPython on the ESP32
#
# Reads one-line text commands from the USB serial link and plays them on
# passive buzzers. Self-contained: needs no other file on the board. Start:
#
#     import synth; synth.run()
#
# It prints "READY <buzzers> <version>" when it is listening.
#
# Commands (one per line, numbers in decimal):
#     N <note> <velocity>   note on  (MIDI note 0-127, velocity 1-127); the
#                           synth picks the buzzer
#     F <note>              note off
#     T <voice> <hz>        sound a frequency on one buzzer (voice 0 = first
#                           pin); 0 Hz silences it. Used for songs.
#     B <value>             pitch bend for N notes, -8192..8191
#     P <0|1>               sustain pedal up / down
#     R <semitones>         pitch bend range, 1-24 (default 2)
#     D <percent>           PWM duty cycle, 1-50 (default 50)
#     V <0|1>               velocity changes loudness off / on (default off)
#     X                     all notes off, pedal up, bend centred
#     K <pin> <pin> ...     use these GPIO pins (1 to 8). Replies
#                           "READY <buzzers> <version>" or "E pins: ..."
#     ?                     report state: "S <note per voice> / <Hz per voice>"
#                           (-1 = silent, -2 = a T tone)
#     I                     report the pins: "I <pin> <pin> ..."
#     M <0|1>               1: start recording when each N/F/T was handled;
#                           0: stop and print the times (for timing tests)
#     Q                     stop the synth and return to the prompt
#
# Ctrl+C also stops it. Unknown or malformed lines are ignored.
import select
import sys
import time
from array import array
from machine import Pin, PWM

VERSION = 2

# GPIO pins with a passive buzzer attached, until a K command changes them
BUZZER_PINS = (18, 19, 21, 25, 32, 33)

_FREE = -1
_TONE = -2              # voice is sounding a raw frequency set by T
_FULL_DUTY = 32768      # 50%
_MAX_LINE = 64
_MAX_PINS = 8
_REC_SIZE = 1200

# Frequency of every MIDI note, rounded to whole Hz as the PWM needs
_NOTE_HZ = tuple(int(440 * 2 ** ((n - 69) / 12) + 0.5) for n in range(128))


class Synth:
    """Assigns notes to buzzers: a free one if there is one, otherwise the
    one that has been sounding longest.

    A PWM output exists only while its note sounds and is created afresh for
    every note or pitch change. Changing the frequency of an existing PWM
    object leaks hardware timers on MicroPython 1.26 for the ESP32 and ends
    in "out of PWM timers" after a few hundred notes."""

    def __init__(self, pins=BUZZER_PINS):
        self.pin_nums = list(pins)
        self.pins = [Pin(p, Pin.OUT, value=0) for p in pins]
        self.pedal = False
        self.bend = 0.0                # current bend in semitones
        self.bend_range = 2
        self.duty = _FULL_DUTY         # duty_u16 at full velocity
        self.velocity_duty = False
        self.rec = None                # array of ticks_us while recording
        self.rec_n = 0
        self._reset_voices()

    def _reset_voices(self):
        n = len(self.pins)
        self.pwms = [None] * n
        self.notes = [_FREE] * n       # MIDI note, _FREE or _TONE per voice
        self.tone_hz = [0] * n         # frequency of a _TONE voice
        self.hz = [0] * n              # frequency sounding on each voice
        self.duty_now = [0] * n        # duty that frequency was started with
        self.started = [0] * n         # order in which the voices started
        self.sustained = [False] * n   # key released, held by the pedal
        self.velocity = [127] * n
        self.clock = 0

    # --- sound -----------------------------------------------------------

    def _sound(self, i):
        """(Re)start voice i at its pitch, with the current bend and duty"""
        note = self.notes[i]
        if note == _TONE:
            hz = self.tone_hz[i]
        elif self.bend:
            hz = int(440 * 2 ** ((note - 69 + self.bend) / 12) + 0.5)
        else:
            hz = _NOTE_HZ[note]
        duty = self.duty
        if self.velocity_duty:
            v = self.velocity[i]
            duty = max(duty * v * v // 16129, 1000)
        pwm = self.pwms[i]
        if pwm is not None:
            if hz == self.hz[i] and duty == self.duty_now[i]:
                return
            self._silence(i)
        try:
            self.pwms[i] = PWM(self.pins[i], freq=hz, duty_u16=duty)
            self.hz[i] = hz
            self.duty_now[i] = duty
        except Exception as e:             # e.g. a frequency PWM cannot make
            self._silence(i)
            print('E voice', i, hz, 'Hz:', repr(e))

    def _silence(self, i):
        """Stop the output of voice i and leave its pin low"""
        pwm = self.pwms[i]
        self.pwms[i] = None
        self.hz[i] = 0
        if pwm is not None:
            try:
                pwm.deinit()
            except Exception:
                pass
        self.pins[i].init(Pin.OUT, value=0)

    def _resound_all(self):
        for i, note in enumerate(self.notes):
            if note != _FREE:
                self._sound(i)

    def _release(self, i):
        self.notes[i] = _FREE
        self.sustained[i] = False
        self._silence(i)

    # --- events ----------------------------------------------------------

    def _pick_voice(self, note):
        notes = self.notes
        if note in notes:                  # same key again: reuse its voice
            return notes.index(note)
        if _FREE in notes:
            return notes.index(_FREE)
        # All busy: prefer a voice whose key is already released (pedal),
        # then the one that started longest ago
        best = 0
        for i in range(1, len(notes)):
            a = (not self.sustained[i], self.started[i])
            b = (not self.sustained[best], self.started[best])
            if a < b:
                best = i
        return best

    def note_on(self, note, velocity=127):
        i = self._pick_voice(note)
        self.clock += 1
        self.notes[i] = note
        self.started[i] = self.clock
        self.sustained[i] = False
        self.velocity[i] = velocity
        self._sound(i)

    def note_off(self, note):
        if note < 0 or note not in self.notes:
            return
        i = self.notes.index(note)
        if self.pedal:
            self.sustained[i] = True
        else:
            self._release(i)

    def tone(self, i, hz):
        """Sound a raw frequency on voice i, whatever it was doing"""
        self.clock += 1
        self.notes[i] = _TONE
        self.tone_hz[i] = hz
        self.started[i] = self.clock
        self.sustained[i] = False
        self.velocity[i] = 127
        self._sound(i)

    def set_pedal(self, down):
        self.pedal = down
        if not down:
            for i in range(len(self.notes)):
                if self.sustained[i]:
                    self._release(i)

    def set_bend(self, value):
        self.bend = value * self.bend_range / 8192
        self._resound_all()

    def all_off(self):
        self.pedal = False
        self.bend = 0.0
        for i in range(len(self.notes)):
            self._release(i)

    def set_pins(self, nums):
        """Change the buzzer pins. The new set is built completely before
        it replaces the old one, so a bad pin leaves the old set in use."""
        if not 1 <= len(nums) <= _MAX_PINS or len(set(nums)) != len(nums):
            print('E pins: need 1 to', _MAX_PINS, 'different pins')
            return
        self.all_off()
        try:
            pins = [Pin(p, Pin.OUT, value=0) for p in nums]
        except Exception as e:
            print('E pins:', repr(e))
            return
        self.pin_nums = list(nums)
        self.pins = pins
        self._reset_voices()
        print('READY', len(pins), VERSION)

    def record(self, on):
        if on:
            if self.rec is None:
                self.rec = array('I', bytes(4 * _REC_SIZE))
            self.rec_n = 0
            return
        rec = self.rec
        n = self.rec_n
        self.rec = None
        print('M', n)
        if rec is not None:
            for k in range(0, n, 16):
                print('m', ' '.join(str(time.ticks_diff(rec[j], rec[0]))
                                    for j in range(k, min(k + 16, n))))
        print('M end')

    def close(self):
        """Release the PWM hardware and leave every pin low"""
        for i in range(len(self.pwms)):
            self._silence(i)

    # --- command lines ---------------------------------------------------

    def handle(self, line):
        """Run one command line (bytes). Bad lines are ignored."""
        p = line.split()
        try:
            c = p[0]
            if c == b'N':
                note = int(p[1])
                vel = int(p[2])
                if 0 <= note <= 127:
                    if vel > 0:
                        self.note_on(note, vel if vel < 127 else 127)
                    else:
                        self.note_off(note)
            elif c == b'F':
                self.note_off(int(p[1]))
            elif c == b'T':
                i = int(p[1])
                hz = int(p[2])
                if 0 <= i < len(self.pins):
                    if hz <= 0:
                        self._release(i)
                    elif hz < 20000:
                        self.tone(i, hz)
            elif c == b'B':
                v = int(p[1])
                if -8192 <= v <= 8191:
                    self.set_bend(v)
                return
            elif c == b'P':
                self.set_pedal(int(p[1]) != 0)
                return
            elif c == b'R':
                v = int(p[1])
                if 1 <= v <= 24:
                    self.bend = self.bend * v / self.bend_range
                    self.bend_range = v
                    self._resound_all()
                return
            elif c == b'D':
                v = int(p[1])
                if 1 <= v <= 50:
                    self.duty = v * 65535 // 100
                    self._resound_all()
                return
            elif c == b'V':
                self.velocity_duty = int(p[1]) != 0
                return
            elif c == b'X':
                self.all_off()
                return
            elif c == b'K':
                self.set_pins([int(x) for x in p[1:]])
                return
            elif c == b'?':
                print('S', ' '.join(str(x) for x in self.notes), '/',
                      ' '.join(str(x) for x in self.hz))
                return
            elif c == b'I':
                print('I', ' '.join(str(x) for x in self.pin_nums))
                return
            elif c == b'M':
                self.record(int(p[1]) != 0)
                return
            else:
                return
            # N, F and T reach here
            if self.rec is not None and self.rec_n < _REC_SIZE:
                self.rec[self.rec_n] = time.ticks_us()
                self.rec_n += 1
        except (ValueError, IndexError):
            pass
        except Exception as e:      # never let one bad event stop the synth
            print('E', repr(e))


def run(pins=BUZZER_PINS):
    """Play until Ctrl+C or a Q line. Buzzers are always left silent."""
    synth = Synth(pins)
    readline = sys.stdin.buffer.readline
    handle = synth.handle
    # Spin until input is waiting rather than blocking in readline(): a
    # blocked read is only woken on the board's 10 ms system tick, which
    # delays every note by a few milliseconds and makes the delay uneven.
    poller = select.poll()
    poller.register(sys.stdin, select.POLLIN)
    waiting = poller.poll
    print('READY', len(synth.pins), VERSION)
    try:
        while True:
            while not waiting(0):
                pass
            line = readline()
            if line == b'Q\n':
                break
            if len(line) <= _MAX_LINE:  # longer than any command: noise
                handle(line)
    except KeyboardInterrupt:
        pass
    finally:
        synth.close()
        print('STOPPED')
