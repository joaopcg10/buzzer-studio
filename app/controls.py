"""The controller map: which knob or pad of the keyboard does what.

A trigger names a MIDI message without its value: "cc:1:70" is controller
70 on channel 1, "note:10:36" a note (a pad), "pc:10:0" a program change.
The map is target -> trigger. Targets are the knob targets below,
"mode:<voice mode>" and "preset:<name>".
"""
import re

from . import patches

# target: (lowest, highest, curve). Curve 2 gives the low end more of the
# knob's travel, where times and rates are easiest to hear.
KNOBS = {
    "width": (1, 50, 1),
    "velocity": (0, 100, 1),
    "attack_width": (1, 50, 1),
    "attack_ms": (0, 1500, 2),
    "lfo_depth": (0, 25, 1),
    "lfo_rate": (0.1, 20, 2),
    "lfo_delay": (0, 2000, 2),
    "detune": (0, 50, 1),
}
KNOB_MODES = ("absolute", "relative", "relative_reversed")
RELATIVE_STEPS = 64         # clicks of a relative knob from one end to the other
SUSTAIN = 64                # the pedal: never a control

_TRIGGER = re.compile(r"^(cc|note|pc):(1[0-6]|[1-9]):(1[01][0-9]|12[0-7]|[1-9]?[0-9])$")

# The numbers usually quoted for the MPK mini: knobs 1-8 on controllers
# 70-77, pads on channel 10 from note 36, bank B from note 44. They are not
# confirmed for the mk3, which is what Learn is for.
DEFAULT = dict(
    [(knob, "cc:1:{}".format(70 + i)) for i, knob in enumerate(KNOBS)]
    + [("preset:" + p["name"], "note:10:{}".format(36 + i))
       for i, p in enumerate(patches.PRESETS[:8])]
    + [("mode:" + m, "note:10:{}".format(44 + i)) for i, m in enumerate(patches.MODES)])


def trigger_of(status, d1, d2):
    """(trigger, value) for a message that can be a control, else None.
    A released pad has value 0."""
    kind = status & 0xF0
    channel = (status & 0x0F) + 1
    if status >= 0xF0:
        return None
    if kind == 0xB0:
        return "cc:{}:{}".format(channel, d1), d2
    if kind == 0x90:
        return "note:{}:{}".format(channel, d1), d2
    if kind == 0x80:
        return "note:{}:{}".format(channel, d1), 0
    if kind == 0xC0:
        return "pc:{}:{}".format(channel, d1), 127
    return None


def fits(target, trigger):
    """A knob target needs a controller; anything can be a button, except
    the sustain pedal"""
    if not isinstance(trigger, str) or not _TRIGGER.match(trigger):
        return False
    kind, _, number = trigger.split(":")
    if kind == "cc" and int(number) == SUSTAIN:
        return False
    return kind == "cc" or target not in KNOBS


def clean(stored, valid_target):
    """A usable map from whatever was stored; None gives the defaults.
    One trigger does one thing: a later duplicate is dropped."""
    source = DEFAULT if not isinstance(stored, dict) else stored
    out, used = {}, set()
    for target, trigger in source.items():
        if isinstance(target, str) and valid_target(target) \
                and fits(target, trigger) and trigger not in used:
            out[target] = trigger
            used.add(trigger)
    return out


def knob_value(target, current, value, mode):
    """The patch value a knob message asks for"""
    low, high, curve = KNOBS[target]
    if mode == "absolute":
        return low + (high - low) * (value / 127) ** curve
    steps = value if value < 64 else value - 128          # 1 = up, 127 = down
    if mode == "relative_reversed":
        steps = -steps
    # Step along the curve, so a click is small where the value is small
    at = ((current - low) / (high - low)) ** (1 / curve)
    at = min(max(at + steps / RELATIVE_STEPS, 0.0), 1.0)
    return low + (high - low) * at ** curve
