# Buzzer Studio

One control panel for the ESP32 buzzer board. It shows whether the board and the MIDI keyboard are connected, and has two modes:

- **Free play**: play the buzzers live from the keyboard (Akai MPK mini 3).
- **Songs**: pick a song from the `music_board\musics` folder and play, pause or stop it. One demo song is included: `tetris_full`.

The buzzer pins are set in the page. They start as the pins in `music_board\config.py`: 18, 19, 21, 25, 32, 33.

```
App window  <--> app (Python, on the PC) --USB serial--> ESP32: synth.py --> buzzers
                    ^-- MIDI keyboard        ^-- music_board\musics\*.json
```

Windows only: the keyboard is read through the Windows MIDI API, and the window uses the WebView2 runtime that ships with Windows 11.

## Start

Double-click the **Buzzer Studio** shortcut on the Desktop, or `run.bat` in this folder. The app opens in its own window.

The first run of `run.bat` on a new PC sets up a Python environment in `.venv` and creates the Desktop shortcut; `tools\make_shortcut.py` recreates the shortcut if it is deleted.

To stop, close the window or use **Quit** in Settings. Both silence the buzzers first. Starting the app while it is already running brings the existing window to the front.

Only one program can use the board's serial port. Close Thonny, `mpremote` and `esp_midi_controller\bridge\bridge.py` before starting, or use **Release port** in Settings while you work with them.

Other ways to run it:

| Command | Result |
|---|---|
| `run.bat --browser` | The same page in your default browser, at `http://127.0.0.1:8765/`. Stop with Ctrl+C. |
| `run.bat --headless` | No window; open the address yourself |

If the app does not start from the shortcut, the reason is in `buzzer_studio.log` in this folder.

## The board needs `synth.py`

The board runs `firmware/synth.py`. If the page says the synth is missing or out of date, release the port (or quit) and run:

```
.venv\Scripts\python.exe tools\upload_firmware.py
```

Then press **Reconnect** in Settings. Nothing else on the board is changed, so a player already on the board keeps working from the prompt.

## The page

| Part | What it does |
|---|---|
| Board indicator | Connected / not found / port in use by another program / released / synth missing or out of date |
| Keyboard indicator | Connected, with its name, or not found |
| Free play | Lights the keys you hold; shows pitch bend, sustain and the note on each buzzer. How many notes play at once depends on the voice mode. Pads (MIDI channel 10) are ignored. |
| Sound | Presets, pulse settings and voice mode; see below |
| Songs | Every `.json` in `music_board\musics`. Play, pause, resume, stop. One tile per buzzer shows the note it is sounding. The keyboard is ignored in this mode. |
| Settings | Buzzer pins (add, remove, test beep, apply, back to defaults), release or reconnect the port, quit |

A song with more voices than there are buzzers still plays; the list says how many notes are left out.

### Pin rules (ESP32-WROOM-32)

| Pins | Rule |
|---|---|
| 1, 3 | Refused: the serial link to the PC |
| 6–11 | Refused: wired to the flash chip |
| 20, 24, 28–31, above 39 | Refused: do not exist |
| 34–39 | Refused: input only |
| 0 | Refused: a buzzer can hold it low at reset and stop the board starting |
| 2, 5, 12, 15 | Allowed with a warning: they affect booting |
| At most 8 | The ESP32 has 8 PWM timers; each sounding pitch needs one |

The pins are stored in `settings.json` on the PC and sent to the board each time it connects. `music_board\config.py` is not changed.

## Sound

A buzzer plays a pulse wave. Its only controls are pitch and pulse width, so the sound is shaped with the width.

| Control | Effect |
|---|---|
| Width | Pulse width of a held note. 50% is hollow, 25% brighter, 12% thin; under about 6% it mostly gets quieter. |
| Touch | How far a soft key press narrows the pulse. 0 ignores how hard you play. |
| Attack | Start width and time: each note starts at one width and moves to Width. Wide to narrow gives a pluck, narrow to wide a swell. |
| Width LFO | Sweeps the width up and down around Width: depth, rate, and a delay before it starts. A slow sweep sounds like a chorus. |
| Voices | **Poly**: one buzzer per key. **Mono**: one key at a time. **Unison**: one key on several detuned buzzers. **Duo**: two detuned buzzers per key. **Chord**: each key plays a chord. |

The pulse settings apply to songs too; voice modes apply to Free play only. The last sound used is kept in `settings.json`. The built-in presets are in `app/patches.py`. "Save as preset" keeps the current sound under a name of your own; your presets are stored in `settings.json`.

### Knobs and pads

The keyboard's knobs and pads control the sound, in Free play and in Songs:

| Control | Does |
|---|---|
| Knobs 1–8 | Width, Touch, Attack start width, Attack time, LFO depth, LFO rate, LFO delay, Detune |
| Pads 1–8, bank A | The first eight presets |
| Pads 1–5, bank B | Voice mode: Poly, Mono, Unison, Duo, Chord |

This assumes the numbers usually quoted for the MPK mini: knobs on controllers 70–77 of channel 1, pads on channel 10 from note 36 (bank B from note 44). If your keyboard sends something else, open Settings, find the row under "Knobs and pads", press **Learn** and move the control. "Last received" shows what the keyboard sent. Pads in CC or Prog Change mode can be learned too, and so can any preset of your own.

Knobs are read as a position from 0 to 127. If a knob is set to relative mode on the keyboard, choose "Steps up and down" under "Knobs send" (or "the other way round" if it runs backwards).

The PC sends the sound to the board once and the board moves the width itself, 100 times a second. Voice modes are worked out on the PC, which tells the board which buzzer plays which pitch.

### What the board can do (measured)

Measured on this ESP32 with `tools/bench_board.py` and `tools/bench_board2.py`:

| Question | Result |
|---|---|
| Changing the width of a sounding note | 24 µs, and the pin gives the width asked for within about 0.5 percentage points from 50% down to 0.1% |
| Starting a note (new PWM) | 0.28 ms |
| Moving the width of 6 notes in one step | 0.2 ms; steps every 5 ms were never more than 1 ms late |
| Pitch | Whole Hz only: exact up to about 500 Hz, 2–5 Hz off above 1 kHz. Detune is therefore sent in whole Hz, at least 1 Hz per buzzer. |
| Changing the pitch of a sounding note in place | Fails with "out of PWM timers" after about 60 changes when buzzers share a pitch, so every pitch change restarts the note |
| Songs with the LFO running | Same worst case (about 10 ms late); typical lateness rises from about 4 ms to 8 ms |

Judged by ear: the volume is the same at every width, so width changes the tone only. A single pitch change is clean, but a slow pitch bend crackles, because the note restarts many times a second.

## Settings file

`settings.json` is created on the first change. Entries you may want to edit by hand:

| Entry | Meaning | Default |
|---|---|---|
| `port` | Board serial port | empty: the first CP210x port |
| `keyboard` | Part of the MIDI input's name | `MPK mini` |
| `music_board` | Folder with the song compiler and the `musics` folder | `music_board` |
| `min_note` | Keys below this MIDI note are moved up by octaves | 36 |
| `transpose` | Semitones added to every key | 0 |
| `http_port` | Port of the page | 8765 |

## How songs are played

The PC reads each song with `music_board\player.py`, the song player of the buzzer board project this app grew out of, so the file formats are whatever that player supports. To add songs, put their `.json` files in `music_board\musics`. That folder is git-ignored apart from the demo song, so your songs stay local. The PC then sends each note to the board at its time. This is what makes pause possible and lets one program on the board serve both modes.

Measured on this board with `tools/timing_check.py`: chords start within about 2 ms of their scheduled time for most songs, and within about 5 ms for the densest ones, with rare events up to 9 ms late. The notes of a six-note chord start over about 2–5 ms.

## Tools and tests

| Command | Purpose |
|---|---|
| `.venv\Scripts\python.exe -m unittest discover -s app/tests -t .` | Desktop tests, no hardware |
| `.venv\Scripts\python.exe tools\selftest.py` | Checks the synth on the board. Makes sound; briefly drives pins 26 and 27. |
| `.venv\Scripts\python.exe tools\timing_check.py --load` | Measures song timing on the board |
| `.venv\Scripts\python.exe tools\timing_check.py --preset Wobble` | The same with a preset's sound |
| `.venv\Scripts\python.exe tools\upload_firmware.py` | Copies `synth.py` to the board |
| `.venv\Scripts\python.exe -m mpremote connect COM5 run tools\bench_board.py` | Times the board's PWM calls (also `bench_board2.py`). Makes sound. |

Quit the app or release the port before running the board tools.

## Layout

| Path | Contents |
|---|---|
| `firmware/synth.py` | The program on the board; its header lists every command |
| `app/engine.py` | The one thread that owns the board: modes, keyboard, song clock, connection states |
| `app/board.py`, `app/midi.py` | Serial link; Windows MIDI input and MIDI-to-command translation |
| `app/patches.py` | Presets, the sound sent to the board, and the voice modes |
| `app/controls.py` | Which knob or pad does what |
| `app/songs.py` | Song folder, compile through `music_board`, sequencer |
| `music_board/` | Song loader and compiler (`player.py` and what it imports), and the `musics` folder |
| `app/pins.py`, `app/settings.py` | Pin rules; stored settings |
| `app/server.py`, `app/web/` | Local web server and the page it serves |
| `app/window.py`, `app/icon.ico` | The desktop window that shows the page |
