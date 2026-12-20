"""Settings kept between runs, in settings.json next to the app folder"""
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATH = os.path.join(ROOT, "settings.json")

DEFAULTS = {
    "pins": None,               # None: the pins in music_board/config.py
    "port": "",                 # "": the first CP210x serial port
    "keyboard": "MPK mini",     # part of the MIDI input's name
    "music_board": os.path.join(ROOT, "music_board"),
    "released": False,          # the board's port was released on purpose
    "http_port": 8765,
    "min_note": 36,             # lower keys are moved up by octaves
    "transpose": 0,
    "patch": None,              # the sound and voice mode last used
    "presets": [],              # your own presets: patches with a name
    "controls": None,           # knob and pad map; None: the usual MPK mini numbers
    "knob_mode": "absolute",    # or relative, relative_reversed
}


class Settings:
    def __init__(self, path=PATH):
        self.path = path
        self.values = dict(DEFAULTS)
        try:
            with open(path, "r", encoding="utf-8") as f:
                stored = json.load(f)
            if isinstance(stored, dict):
                self.values.update({k: v for k, v in stored.items() if k in DEFAULTS})
        except (OSError, ValueError):
            pass

    def __getitem__(self, key):
        return self.values[key]

    def set(self, key, value):
        self.values[key] = value
        if self.path:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.values, f, indent=2)
            os.replace(tmp, self.path)
