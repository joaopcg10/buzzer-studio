"""Which GPIO pins of an ESP32-WROOM-32 dev board may drive a buzzer"""

MAX_PINS = 8        # the ESP32 has 8 PWM timers; each sounding pitch needs one

_REFUSED = {
    0: "holds the board in download mode at reset if a buzzer pulls it low",
    1: "is the serial link to the PC",
    3: "is the serial link to the PC",
}
_REFUSED.update({p: "is wired to the flash chip" for p in range(6, 12)})
_REFUSED.update({p: "does not exist on this chip" for p in (20, 24, 28, 29, 30, 31)})
_REFUSED.update({p: "is input only" for p in range(34, 40)})

_WARNED = {
    2: "affects booting and is usually the on-board LED",
    5: "affects booting",
    12: "affects booting: the board may not start if it is pulled high",
    15: "affects booting",
}


def validate(pins):
    """Returns (errors, warnings), each a list of sentences. The pins may
    be used when errors is empty."""
    errors = []
    warnings = []
    if not isinstance(pins, (list, tuple)) or not pins:
        return ["At least one pin is needed."], warnings
    if len(pins) > MAX_PINS:
        errors.append("At most {} pins can be used.".format(MAX_PINS))
    seen = set()
    for pin in pins:
        if isinstance(pin, bool) or not isinstance(pin, int):
            errors.append("{!r} is not a pin number.".format(pin))
        elif pin in seen:
            errors.append("Pin {} is listed twice.".format(pin))
        elif pin < 0 or pin > 39:
            errors.append("Pin {} does not exist; pins are 0 to 39.".format(pin))
        elif pin in _REFUSED:
            errors.append("Pin {} cannot be used: it {}.".format(pin, _REFUSED[pin]))
        elif pin in _WARNED:
            warnings.append("Pin {} {}.".format(pin, _WARNED[pin]))
        if isinstance(pin, int):
            seen.add(pin)
    return errors, warnings
