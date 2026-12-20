# Roadmap

What Buzzer Studio has now, and what comes next. The order follows the research report (`esp_midi_controller\reports\Buzzer Studio synth features.md`) adjusted by what the board measurements showed.

## Done (commit 98c54ee, 2026-12-20)

- **Sound panel**: 11 presets; pulse width, touch (velocity narrows the pulse), attack (start width and time), width LFO (depth, rate, delay); waveform preview.
- **Voice modes** for Free play: Poly, Mono with legato, Unison (2–6 detuned buzzers), Duo, Chord (octave, fifth, major, minor, sus4, seventh).
- **Buzzer tiles in Free play**: the note on each buzzer.
- **Firmware version 3**: `O` (pitch on one buzzer, with detune and legato), `W` (sound: width, velocity, attack, LFO), `Y` (width report); the board moves the width itself 100 times a second.
- **Board measurements** (`tools/bench_board.py`, `tools/bench_board2.py`), results in the README.

What the measurements settled:

- Width changes are cheap (24 µs) and accurate, so anything built on width is safe.
- Pitch is whole Hz only, and changing it restarts the note. Anything built on moving pitch (vibrato, glide, drums, fast arpeggio) depends on whether that restart is audible.

## Step 0: two listening checks (done 2026-12-20)

1. **Width against loudness.** The volume does not drop at any width, on low, middle or high keys. Width is a tone control only, so the fade-out envelope and the echo voice are dropped.
2. **Clicks on pitch restarts.** A single pitch change is clean: Mono legato has no click, and a fast joystick bend sounds fine. A slow bend crackles a lot, because the note restarts many times a second in steps of 1 Hz. So one-off and fast pitch moves are safe; slow continuous ones are not.

## Step 1: hands on the controller (done 2026-12-20; knobs confirmed on the keyboard)

- **Knobs to sound**: the 8 knobs set width, touch, attack start, attack time, LFO depth, LFO rate, LFO delay and detune.
- **Pads to presets**: bank A chooses the first 8 presets; bank B chooses the voice mode.
- **Learn mode** in Settings, with a "Last received" line showing what the keyboard sent.
- **Your own presets**: save the current sound under a name, delete it, stored in `settings.json`.
- Panic was built and then removed: it had no use.

Still open: whether the default numbers (controllers 70–77, pads from note 36 on channel 10) match this keyboard, and which way its knobs count in relative mode. Reading the keyboard's program over SysEx was left out.

## Step 2: moving pitch (1–2 days, firmware and PC)

Listening check 2 showed that slow continuous pitch movement crackles and fast movement does not.

- **Bend fix first**: the slow joystick bend crackles today. Try limiting how often a held note may restart, and moving in larger steps; a small test tool plays the same bend at several restart rates to find what sounds clean.
- **Glide**: a fast stepped slide between notes, with a time setting and a "legato only" switch, for Mono and Unison.
- **Vibrato**: only if the bend fix finds a clean restart rate. Otherwise dropped; the width LFO stays the way to add movement.
- Runs in the board's 10 ms tick, like the width LFO.

## Step 3: drums and chip effects (2–3 days, firmware)

- **Drum pads**: kick (fast downward sweep), tom, snare (sweep then a gap), hi-hat (rapid random pitches). A drum takes one buzzer for its length.
- **Fast arpeggio**: one buzzer cycles through a chord 50 times a second, the classic chiptune chord. Frees buzzers in Chord mode.

Both rely on large, fast pitch jumps, which the listening check found clean.

## Step 4: playing aids (about half a day each, PC only)

- Hold/latch, octave shift and transpose on the page.
- Scale lock: wrong keys move to the nearest note of a chosen scale.
- Strum: the notes of a chord start a few milliseconds apart.
- Note repeat while a key is held.

## Step 5: clock, arpeggiator, sequencer (3–5 days, PC only)

- **Tempo clock** with tap tempo, shared by everything below.
- **Arpeggiator**: up, down, up-down, random, as played; octaves, rate, gate, latch. Lower priority than it looks, because the MPK mini 3 has its own.
- **Looper**: record what you play, loop it, play over it. It shares the six buzzers with live playing, so it needs a rule for who wins.
- **Step sequencer**: 16 steps of note, tie or rest; keys transpose it.

## Step 6: MIDI files (1–2 days, PC only)

- **Import** a `.mid` file into the song list, reduced to six voices: melody and bass protected, drums on their own buzzer or dropped.
- **Export** a recorded loop as a `.mid` file.
- Uses the `mido` package (worked on Python 3.14 in a quick test; it does not declare support).

## Later, hardware

- Drive each buzzer from two pins in opposite phase for about +6 dB. Needs 12 pins; untested.
- An I2S amplifier and a speaker for real waveforms and volume. A firmware rewrite, and the six separate buzzers are given up.

## Not planned

True noise, samples, per-voice volume and filters: not possible with one PWM pin per buzzer under MicroPython.
