# voices.py - One buzzer per voice
#
# Each note gets a fresh PWM object that is released when the note ends.
# This is deliberate: on the ESP32, PWM outputs that have the same frequency
# share a hardware timer, and MicroPython changes that shared timer when one
# of them is given a new frequency, which detunes the other buzzer. It also
# only has 8 timers. A PWM object whose frequency never changes, and that is
# released as soon as the note ends, avoids both problems. Creating and
# releasing one takes about half a millisecond.
from machine import Pin, PWM
import config

_DUTY_ON = 32768  # 50% duty cycle


class Voice:
    """A single buzzer"""

    def __init__(self, pin_num):
        self.pin_num = pin_num
        self.freq = 0          # frequency currently sounding, 0 = silent
        self._pin = Pin(pin_num, Pin.OUT)
        self._pin.value(0)
        self._pwm = None

    def note_on(self, freq):
        """Start (or change to) a frequency. Returns True if it is sounding."""
        freq = int(freq)
        if freq <= 0 or freq >= config.MAX_FREQ:
            self.note_off()
            return False
        if self._pwm is not None:
            if freq == self.freq:
                return True
            self._release()
        try:
            self._pwm = PWM(self._pin, freq=freq, duty_u16=_DUTY_ON)
        except (ValueError, OSError, RuntimeError) as e:
            print("Pin {}: cannot play {} Hz ({})".format(self.pin_num, freq, e))
            self._pwm = None
            self.freq = 0
            self._pin.init(Pin.OUT)
            self._pin.value(0)
            return False
        self.freq = freq
        return True

    def _release(self):
        self.freq = 0
        if self._pwm is not None:
            try:
                self._pwm.deinit()
            except (ValueError, OSError, RuntimeError):
                pass
            self._pwm = None
        # Leave the pin as a plain output driven low, so the buzzer is silent
        self._pin.init(Pin.OUT)
        self._pin.value(0)

    def note_off(self):
        """Silence the buzzer and free its PWM timer"""
        self._release()

    def deinit(self):
        """Release the PWM hardware and leave the pin low"""
        self._release()


class VoicePool:
    """All the buzzers, addressed by index (0 = first configured pin)"""

    def __init__(self, pins=None):
        self.pins = tuple(pins if pins is not None else config.BUZZER_PINS)
        self.voices = [Voice(p) for p in self.pins]

    def __len__(self):
        return len(self.voices)

    def index_of(self, pin_num):
        """Voice index for a GPIO number, or None if it has no buzzer"""
        for i, p in enumerate(self.pins):
            if p == pin_num:
                return i
        return None

    def note_on(self, index, freq):
        return self.voices[index].note_on(freq)

    def note_off(self, index):
        self.voices[index].note_off()

    def all_off(self):
        for v in self.voices:
            v.note_off()

    def deinit(self):
        for v in self.voices:
            v.deinit()
