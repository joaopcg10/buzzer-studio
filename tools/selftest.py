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
        rng = random.Random(7)
        board.errors.clear()
        for i in range(6000):
            voice = rng.randrange(6)
            hz = rng.choice([0, 0, rng.randrange(65, 2100)])
            board.send(["T {} {}".format(voice, hz)])
            time.sleep(0.003)
            if i % 300 == 0:
                board.poll()
        board.send(["X"])
        notes, hz = board.state(timeout=10)
        check("6000 random T events: no errors, nothing stuck",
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
