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
#     O <voice> <cents> <velocity> [<hz offset>]
#                           sound a pitch on one buzzer, for a caller that
#                           picks the buzzers itself. cents = MIDI note x 100;
#                           pitch bend applies; the offset detunes by whole
#                           Hz. Velocity 0 changes the pitch of a sounding
#                           voice without restarting its envelope (legato).
#                           "T <voice> 0" ends it.
#     W <width> <velocity> <attack> <attack ms> <lfo> <lfo rate> <lfo delay>
#                           the sound of every voice. width: pulse width in
#                           tenths of a percent, 5-500. velocity: 0-100, how
#                           far a soft key narrows the pulse. attack: width a
#                           note starts at (0 = none), reaching <width> after
#                           <attack ms>. lfo: sweep of the width, +- tenths of
#                           a percent (0 = none), rate in tenths of a Hz,
#                           starting <lfo delay> ms into the note.
#     B <value>             pitch bend for N notes, -8192..8191
#     P <0|1>               sustain pedal up / down
#     R <semitones>         pitch bend range, 1-24 (default 2)
#     D <percent>           pulse width, 1-50 (default 50); W in whole percent
#     V <0|1>               velocity narrows the pulse off / on (default off)
#     X                     all notes off, pedal up, bend centred
#     K <pin> <pin> ...     use these GPIO pins (1 to 8). Replies
#                           "READY <buzzers> <version>" or "E pins: ..."
#     ?                     report state: "S <note per voice> / <Hz per voice>"
#                           (-1 = silent, -2 = a T tone)
#     I                     report the pins: "I <pin> <pin> ..."
#     Y                     report the pulse width of each voice now, in
#                           tenths of a percent: "Y <width> <width> ..."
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

VERSION = 3

# GPIO pins with a passive buzzer attached, until a K command changes them
BUZZER_PINS = (18, 19, 21, 25, 32, 33)

_FREE = -1
_TONE = -2              # voice is sounding a raw frequency set by T
_KEYED = -3             # voice is sounding a pitch set by O
_FULL_DUTY = 32768      # 50%
_MIN_DUTY = 200         # 0.3%: narrower is silent
_TICK_MS = 10           # how often envelopes and the LFO move the pulse width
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
    in "out of PWM timers" after a few dozen changes when voices share a
    pitch. Changing its pulse width is safe and takes 25 microseconds, so
    the envelope and the LFO work on the width only."""

    def __init__(self, pins=BUZZER_PINS):
        self.pin_nums = list(pins)
        self.pins = [Pin(p, Pin.OUT, value=0) for p in pins]
        self.pedal = False
        self.bend = 0.0                # current bend in semitones
        self.bend_range = 2
        self.duty = _FULL_DUTY         # duty_u16 at full velocity
        self.vel_amount = 0            # 0-100: how far velocity narrows it
        self.attack = 0                # duty_u16 a note starts at, 0 = none
        self.attack_ms = 0
        self.lfo = 0                   # duty_u16 swing each way, 0 = none
        self.lfo_period = 200          # ms
        self.lfo_delay = 0             # ms
        self.moving = False            # the width changes while a note sounds
        self.rec = None                # array of ticks_us while recording
        self.rec_n = 0
        self._reset_voices()

    def _reset_voices(self):
        n = len(self.pins)
        self.pwms = [None] * n
        self.notes = [_FREE] * n       # MIDI note, _FREE or _TONE per voice
        self.tone_hz = [0] * n         # frequency of a _TONE voice
        self.cents = [0] * n           # pitch of a _KEYED voice
        self.offset = [0] * n          # its detune in Hz
        self.t_on = [0] * n            # ticks_ms when the note started
        self.target = [_FULL_DUTY] * n # duty the note settles at
        self.hz = [0] * n              # frequency sounding on each voice
        self.duty_now = [0] * n        # duty that frequency was started with
        self.started = [0] * n         # order in which the voices started
        self.sustained = [False] * n   # key released, held by the pedal
        self.velocity = [127] * n
        self.clock = 0

    # --- sound -----------------------------------------------------------

    def _set_target(self, i):
        """Duty voice i settles at, from the width and its velocity"""
        d = self.duty
        if self.vel_amount:
            v = self.velocity[i]
            d -= (d - d * v * v // 16129) * self.vel_amount // 100
        self.target[i] = d

    def _duty_at(self, i, now):
        """Duty of voice i at time now: target, attack and LFO"""
        d = self.target[i]
        if self.moving:
            age = time.ticks_diff(now, self.t_on[i])
            if age < self.attack_ms and self.attack:
                d = self.attack + (d - self.attack) * age // self.attack_ms
            lfo = self.lfo
            if lfo and age >= self.lfo_delay:
                # triangle: 0, up to +lfo, down to -lfo, back to 0
                y = (age - self.lfo_delay) % self.lfo_period * 4 * lfo // self.lfo_period
                if y > 3 * lfo:
                    y -= 4 * lfo
                elif y > lfo:
                    y = 2 * lfo - y
                d += y
                if d > _FULL_DUTY:         # past 50% sounds the same as before it
                    d = 65536 - d
        return d if d > _MIN_DUTY else _MIN_DUTY

    def tick(self, now):
        """Move the pulse width of every sounding voice"""
        pwms = self.pwms
        for i in range(len(pwms)):
            pwm = pwms[i]
            if pwm is not None:
                d = self._duty_at(i, now)
                if d != self.duty_now[i]:
                    pwm.duty_u16(d)
                    self.duty_now[i] = d

    def _sound(self, i):
        """(Re)start voice i at its pitch, with the current bend and duty"""
        note = self.notes[i]
        if note == _TONE:
            hz = self.tone_hz[i]
        elif note == _KEYED:
            hz = int(440 * 2 ** ((self.cents[i] / 100 - 69 + self.bend) / 12) + 0.5) + self.offset[i]
            if hz < 20:
                hz = 20
        elif self.bend:
            hz = int(440 * 2 ** ((note - 69 + self.bend) / 12) + 0.5)
        else:
            hz = _NOTE_HZ[note]
        duty = self._duty_at(i, time.ticks_ms())
        pwm = self.pwms[i]
        if pwm is not None:
            if hz == self.hz[i]:
                if duty != self.duty_now[i]:
                    pwm.duty_u16(duty)
                    self.duty_now[i] = duty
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
        self.t_on[i] = time.ticks_ms()
        self._set_target(i)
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
        self.t_on[i] = time.ticks_ms()
        self._set_target(i)
        self._sound(i)

    def key(self, i, cents, velocity, offset):
        """Sound a pitch on voice i. Velocity 0: only change the pitch."""
        if velocity > 0 or self.notes[i] != _KEYED:
            self.clock += 1
            self.started[i] = self.clock
            self.velocity[i] = velocity if 0 < velocity < 127 else 127
            self.t_on[i] = time.ticks_ms()
            self._set_target(i)
        self.notes[i] = _KEYED
        self.cents[i] = cents
        self.offset[i] = offset
        self.sustained[i] = False
        self._sound(i)

    def set_sound(self, width, vel, attack, attack_ms, lfo, rate, delay):
        self.duty = width * 65536 // 1000
        self.vel_amount = vel
        self.attack = attack * 65536 // 1000 if attack_ms else 0
        self.attack_ms = attack_ms
        self.lfo = lfo * 65536 // 1000
        self.lfo_period = 10000 // rate
        self.lfo_delay = delay
        self.moving = bool(self.attack or self.lfo)
        for i in range(len(self.notes)):
            self._set_target(i)
        self.tick(time.ticks_ms())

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
            elif c == b'O':
                i = int(p[1])
                cents = int(p[2])
                if 0 <= i < len(self.pins) and 0 <= cents <= 12700:
                    self.key(i, cents, int(p[3]), int(p[4]) if len(p) > 4 else 0)
            elif c == b'W':
                v = [int(x) for x in p[1:8]]
                if (5 <= v[0] <= 500 and 0 <= v[1] <= 100 and 0 <= v[2] <= 500
                        and 0 <= v[3] <= 10000 and 0 <= v[4] <= 500
                        and 1 <= v[5] <= 300 and 0 <= v[6] <= 10000):
                    self.set_sound(*v)
                else:
                    print('E sound: out of range')
                return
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
                    self.duty = v * 65536 // 100
                    for i in range(len(self.notes)):
                        self._set_target(i)
                    self.tick(time.ticks_ms())
                return
            elif c == b'V':
                self.vel_amount = 100 if int(p[1]) != 0 else 0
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
            elif c == b'Y':
                print('Y', ' '.join(str(self.duty_now[i] * 1000 // 65536 if self.pwms[i] else 0)
                                    for i in range(len(self.pwms))))
                return
            elif c == b'I':
                print('I', ' '.join(str(x) for x in self.pin_nums))
                return
            elif c == b'M':
                self.record(int(p[1]) != 0)
                return
            else:
                return
            # N, F, T and O reach here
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
    ticks_ms = time.ticks_ms
    ticks_diff = time.ticks_diff
    next_tick = ticks_ms()
    try:
        while True:
            if waiting(0):
                line = readline()
                if line == b'Q\n':
                    break
                if len(line) <= _MAX_LINE:  # longer than any command: noise
                    handle(line)
            now = ticks_ms()
            if ticks_diff(now, next_tick) >= 0:
                next_tick = time.ticks_add(now, _TICK_MS)
                if synth.moving:
                    synth.tick(now)
    except KeyboardInterrupt:
        pass
    finally:
        synth.close()
        print('STOPPED')
