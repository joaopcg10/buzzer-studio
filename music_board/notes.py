# notes.py - Note names to frequencies for ESP32 passive buzzers
# Equal temperament, A4 = 440 Hz. Frequencies are computed from MIDI note
# numbers (C4 = 60, A4 = 69) instead of being stored in a table.

# Frequency used for a rest / silence
REST = 0

_SEMITONES = {'C': 0, 'D': 2, 'E': 4, 'F': 5, 'G': 7, 'A': 9, 'B': 11}
_cache = {}


def is_rest(name):
    """True if the name means silence"""
    return isinstance(name, str) and name.strip().upper() == 'REST'


def note_to_midi(name):
    """Convert a note name to its MIDI number: 'C4' -> 60, 'Bb3' -> 58.

    The letter may be upper or lower case, '#' is a sharp, and 'b' or 'B'
    after the letter is a flat ('Bb4', 'bb4' and 'BB4' are all B-flat 4).
    Returns None for rests and anything that is not a note name.
    """
    if not isinstance(name, str):
        return None
    s = name.strip()
    if len(s) < 2:
        return None
    letter = s[0].upper()
    if letter not in _SEMITONES:
        return None
    semitone = _SEMITONES[letter]
    octave = s[1:]
    if octave[0] == '#':
        semitone += 1
        octave = octave[1:]
    elif octave[0] in 'bB':
        semitone -= 1
        octave = octave[1:]
    if not octave or not octave.isdigit():
        return None
    return 12 * (int(octave) + 1) + semitone


def midi_to_freq(midi):
    """Frequency in Hz (float) of a MIDI note number"""
    return 440 * 2 ** ((midi - 69) / 12)


def get_note(name):
    """Frequency in whole Hz for a note name, or REST (0) if it is not a note"""
    freq = _cache.get(name)
    if freq is None:
        midi = note_to_midi(name)
        freq = REST if midi is None else int(midi_to_freq(midi) + 0.5)
        _cache[name] = freq
    return freq


def transpose(name, semitones):
    """Frequency of a note moved up (or down) by a number of semitones"""
    midi = note_to_midi(name)
    if midi is None:
        return REST
    return int(midi_to_freq(midi + semitones) + 0.5)
