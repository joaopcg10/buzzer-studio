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
| Free play | Lights the keys you hold; shows pitch bend and sustain. Up to as many notes at once as there are buzzers; one more replaces the note held longest. Pads (MIDI channel 10) are ignored. |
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
| `.venv\Scripts\python.exe tools\upload_firmware.py` | Copies `synth.py` to the board |

Quit the app or release the port before running the three board tools.

## Layout

| Path | Contents |
|---|---|
| `firmware/synth.py` | The program on the board; its header lists every command |
| `app/engine.py` | The one thread that owns the board: modes, keyboard, song clock, connection states |
| `app/board.py`, `app/midi.py` | Serial link; Windows MIDI input and MIDI-to-command translation |
| `app/songs.py` | Song folder, compile through `music_board`, sequencer |
| `music_board/` | Song loader and compiler (`player.py` and what it imports), and the `musics` folder |
| `app/pins.py`, `app/settings.py` | Pin rules; stored settings |
| `app/server.py`, `app/web/` | Local web server and the page it serves |
| `app/window.py`, `app/icon.ico` | The desktop window that shows the page |
