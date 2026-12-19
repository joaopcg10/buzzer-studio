# config.py - Hardware and playback settings for the buzzer board

# GPIO pins with a passive buzzer attached, in voice order.
# Songs in the "voices" format use them in this order (voice 1 -> first pin).
BUZZER_PINS = (18, 19, 21, 25, 32, 33)

# Tempo used when neither the song file nor the user gives one
DEFAULT_TEMPO = 120

# Silence inserted at the end of every note so repeated notes stay distinct.
# It is taken out of the note's own length, so it never slows the song down.
NOTE_GAP_MS = 8

# Frequencies at or above this are ignored
MAX_FREQ = 20000

# Folder that holds the song files
MUSIC_DIR = "musics"
