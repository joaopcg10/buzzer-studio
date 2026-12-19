# timings.py - Note lengths for the buzzer player
# A duration is either a name ('quarter', 'dotted_half', 'q', ...) or a
# number of beats (1 = quarter note, 0.5 = eighth note, ...).

# Length of each named duration in beats (quarter note = 1 beat)
DURATION_BEATS = {
    'whole': 4,
    'half': 2,
    'quarter': 1,
    'eighth': 0.5,
    'sixteenth': 0.25,
    'thirty_second': 0.125,

    # Dotted notes (1.5x)
    'dotted_whole': 6,
    'dotted_half': 3,
    'dotted_quarter': 1.5,
    'dotted_eighth': 0.75,
    'dotted_sixteenth': 0.375,

    # Triplets (2/3)
    'triplet_half': 4 / 3,
    'triplet_quarter': 2 / 3,
    'triplet_eighth': 1 / 3,
    'triplet_sixteenth': 1 / 6,

    # Shortcuts
    'w': 4, 'h': 2, 'q': 1, 'e': 0.5, 's': 0.25, 't': 0.125,
    'dw': 6, 'dh': 3, 'dq': 1.5, 'de': 0.75, 'ds': 0.375,
}


def is_known_duration(duration):
    """True if the duration is a positive number of beats or a known name"""
    if isinstance(duration, (int, float)):
        return duration > 0
    return isinstance(duration, str) and duration.lower() in DURATION_BEATS


def duration_beats(duration):
    """Length in beats. Unknown durations count as a quarter note (1 beat)."""
    if isinstance(duration, (int, float)):
        return duration if duration > 0 else 1
    if isinstance(duration, str):
        return DURATION_BEATS.get(duration.lower(), 1)
    return 1


class Tempo:
    """Converts between beats and milliseconds at a given BPM"""

    def __init__(self, bpm=120):
        self.set_bpm(bpm)

    def set_bpm(self, bpm):
        """Change the tempo"""
        if bpm <= 0:
            raise ValueError("BPM must be positive")
        self.bpm = bpm
        self.ms_per_beat = 60000 / bpm

    def get_duration(self, duration):
        """Length in milliseconds of a duration name or number of beats"""
        return duration_beats(duration) * self.ms_per_beat

    def ms_to_beats(self, milliseconds):
        return milliseconds / self.ms_per_beat

    def beats_to_ms(self, beats):
        return beats * self.ms_per_beat
