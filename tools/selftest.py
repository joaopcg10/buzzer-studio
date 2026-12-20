"""Check the synth on the board without the keyboard. Makes sound.

    python tools/selftest.py [COM5]

Close Buzzer Studio first: only one program can use the board's port.
Pins 26 and 27 are driven briefly to test eight outputs at once.
"""
import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.board import Board, BoardError, find_port

PINS = [18, 19, 21, 25, 32, 33]
EXTRA = [26, 27]
failures = 0


def check(label, ok, detail=""):
    global failures
    print("  {} {}{}".format("ok  " if ok else "FAIL", label,
                             "  " + str(detail) if detail and not ok else ""))
    if not ok:
        failures += 1


def main():
    port = sys.argv[1] if len(sys.argv) > 1 else find_port()
    if not port:
        sys.exit("No board found")
    board = Board(port)
    try:
        n = board.start(PINS)
        print("Synth version {} on {}, {} buzzers".format(board.version, port, n))
        check("pins set on start", board.pins() == PINS, board.pins())

        # --- N / F, as the keyboard uses them --------------------------
        board.send(["N 60 100"])
        notes, hz = board.state()
        check("N plays middle C at 262 Hz", notes[0] == 60 and hz[0] == 262, (notes, hz))
        board.send(["F 60"])
        notes, hz = board.state()
        check("F silences it", set(notes) == {-1} and not any(hz), (notes, hz))
        for note in (60, 64, 67, 72, 76, 79):
            board.send(["N {} 100".format(note)])
        board.send(["N 84 100"])
        notes, _ = board.state()
        check("a seventh note takes over the oldest",
              sorted(notes) == [64, 67, 72, 76, 79, 84], notes)
        board.send(["X"])

        # --- T, as songs use it ----------------------------------------
        board.send(["T 2 440", "T 5 440"])
        notes, hz = board.state()
        check("T sounds the same pitch on two chosen buzzers",
              hz == [0, 0, 440, 0, 0, 440] and notes[2] == -2, (notes, hz))
        time.sleep(0.2)
        board.send(["T 2 0"])
        _, hz = board.state()
        check("T 0 silences one voice only", hz == [0, 0, 0, 0, 0, 440], hz)
        board.send(["T 9 440", "T -1 440", "T 0 99999", "T 0", "T x y"])
        _, hz = board.state()
        check("out-of-range T lines are ignored", hz == [0, 0, 0, 0, 0, 440], hz)
        board.send(["X"])

        # --- O, as free play uses it ------------------------------------
        board.send(["O 0 6900 100", "O 1 6900 100 3", "O 2 6950 100"])
        notes, hz = board.state()
        check("O sounds a pitch, a detuned one and a quarter tone",
              hz[:3] == [440, 443, 453] and notes[:3] == [-3, -3, -3], (notes, hz))
        board.send(["B 4096"])
        _, hz = board.state()
        check("pitch bend moves O voices and keeps the detune",
              hz[:3] == [466, 469, 480], hz)
        board.send(["B 0", "O 0 7200 0"])
        _, hz = board.state()
        check("O with velocity 0 changes the pitch", hz[0] == 523, hz)
        board.send(["T 1 0", "O 9 6900 100", "O 0 99999 100"])
        _, hz = board.state()
        check("T 0 ends an O voice; bad O lines are ignored",
              hz == [523, 0, 453, 0, 0, 0], hz)
        board.send(["X"])

        # --- W: pulse width, velocity, attack, LFO ----------------------
        def near(a, b, slack=4):
            return abs(a - b) <= slack

        board.send(["W 250 0 0 0 0 50 0", "O 0 6900 127", "O 1 6900 40"])
        w = board.widths()
        check("W sets the pulse width", near(w[0], 250) and near(w[1], 250) and w[2] == 0, w)
        board.send(["W 125 0 0 0 0 50 0"])
        w = board.widths()
        _, hz = board.state()
        check("W changes sounding notes without restarting them",
              near(w[0], 125) and near(w[1], 125) and hz[:2] == [440, 440], (w, hz))
        board.send(["W 400 100 0 0 0 50 0"])
        w = board.widths()
        check("velocity narrows the pulse of a soft note",
              near(w[0], 400) and near(w[1], 400 * 40 * 40 // 16129), w)
        board.send(["X", "W 100 0 500 400 0 50 0", "O 0 6900 127"])
        first = board.widths()[0]
        time.sleep(0.2)
        middle = board.widths()[0]
        time.sleep(0.4)
        last = board.widths()[0]
        check("attack: the width moves from 50% to 10% in 0.4 s",
              first > 400 and 200 < middle < 400 and near(last, 100), (first, middle, last))
        board.send(["X", "W 250 0 0 0 150 40 0", "O 0 6900 127", "O 1 7200 127"])
        seen = []
        for _ in range(40):
            seen.append(board.widths()[0])
            time.sleep(0.01)
        check("LFO sweeps the width between 10% and 40%",
              near(min(seen), 100, 15) and near(max(seen), 400, 15), (min(seen), max(seen)))
        _, hz = board.state()
        check("the pitches stay put while the LFO runs", hz[:2] == [440, 523], hz)
        board.send(["W 250 0 0 0 150 40 500", "O 0 6900 127"])
        time.sleep(0.2)
        early = board.widths()[0]
        check("LFO delay holds the width at first", near(early, 250), early)
        board.errors.clear()
        board.send(["W 0 0 0 0 0 50 0", "W 250 0 0 0 0 0 0", "W 250"])
        time.sleep(0.05)
        board.poll()
        check("out-of-range W lines are refused", len(board.errors) == 2, board.errors)
        board.send(["X"])

        # --- K ----------------------------------------------------------
        board.send(["T 0 300", "T 3 500"])
        check("pin change while notes sound", board.set_pins([18, 19, 21, 25, 32]) == 5)
        notes, hz = board.state()
        check("five voices, all silent after the change",
              len(notes) == 5 and not any(hz), (notes, hz))
        try:
            board.set_pins([18, 99])
            check("a pin that does not exist is refused", False, "accepted")
        except BoardError as e:
            check("a pin that does not exist is refused", e.kind == "bad_pins", e)
        check("the old pins stay after a refused change",
              board.pins() == [18, 19, 21, 25, 32], board.pins())
        try:
            board.set_pins([18, 18])
            check("duplicate pins are refused", False, "accepted")
        except BoardError as e:
            check("duplicate pins are refused", e.kind == "bad_pins", e)

        # Eight pins: the longest K line, and eight different pitches at once
        check("eight pins accepted", board.set_pins(PINS + EXTRA) == 8)
        for count in (7, 8):
            board.errors.clear()
            board.send(["T {} {}".format(v, 300 + 97 * v) for v in range(count)])
            _, hz = board.state()
            time.sleep(0.4)
            check("{} different pitches at once".format(count),
                  hz[:count] == [300 + 97 * v for v in range(count)] and not board.errors,
                  (hz, board.errors))
            board.send(["X"])
        check("back to six pins", board.set_pins(PINS) == 6)

        # --- endurance --------------------------------------------------
        # with an attack and a fast LFO running, as the busiest case
        rng = random.Random(7)
        board.errors.clear()
        board.send(["W 250 50 500 80 200 120 0"])
        for i in range(6000):
            voice = rng.randrange(6)
            hz = rng.choice([0, 0, rng.randrange(65, 2100)])
            if i % 3:
                board.send(["T {} {}".format(voice, hz)])
            else:
                board.send(["O {} {} {} {}".format(voice, rng.randrange(3600, 9600),
                                                   rng.randrange(1, 128), rng.randrange(-5, 6))
                            if hz else "T {} 0".format(voice)])
            time.sleep(0.003)
            if i % 300 == 0:
                board.poll()
        board.send(["X"])
        notes, hz = board.state(timeout=10)
        board.send(["W 500 0 0 0 0 50 0"])
        check("6000 random T and O events with LFO: no errors, nothing stuck",
              not any(hz) and not board.errors and not board.stopped,
              (hz, board.errors[:3]))

        # --- timing record ---------------------------------------------
        board.send(["M 1", "T 0 440", "T 0 0", "T 1 440", "T 1 0", "M 0"])
        line = board.wait_line("M ")
        check("timing record counts four events", line == "M 4", line)
        board.wait_line("M end")
    finally:
        board.close()
    print("PASSED" if not failures else "{} check(s) FAILED".format(failures))
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
