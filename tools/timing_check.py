"""Measure how accurately a song played from the PC arrives at the board.

    python tools/timing_check.py [song ...] [--load] [--port COM5]

The synth records when it handled each event; this compares those times
with the song's own timeline. --load adds a busy Python thread, to stand in
for the web page being served during playback. Makes sound.
"""
import argparse
import os
import statistics
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.board import Board, find_port
from app import patches
from app.songs import Library, Sequencer

MUSIC_BOARD = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "music_board")


def play(board, song, buzzers):
    """The same wait as the engine uses: short sleeps against a clock"""
    seq = Sequencer(song, buzzers)
    sent = []                                   # timeline time of each event
    start = time.perf_counter() + 0.1
    while True:
        nxt = seq.next_ms()
        if nxt is None:
            break
        wait = start + nxt / 1000 - time.perf_counter()
        if wait > 0.002:
            time.sleep(min(wait - 0.0015, 0.002))
            continue
        if wait > 0:
            continue                            # last moments: spin
        before = seq.index
        board.send(seq.due((time.perf_counter() - start) * 1000))
        sent += [seq.events[i][0] for i in range(before, seq.index)]
        board.poll()
    return sent


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("songs", nargs="*", default=["tetris_full"])
    ap.add_argument("--load", action="store_true")
    ap.add_argument("--port")
    ap.add_argument("--preset", default="Square", help="sound to play with")
    args = ap.parse_args()

    library = Library(MUSIC_BOARD)
    board = Board(args.port or find_port())
    stop = threading.Event()
    if args.load:
        def busy():
            import json
            blob = {"k": list(range(200))}
            while not stop.is_set():
                json.dumps(blob)
                time.sleep(0.02)
        threading.Thread(target=busy, daemon=True).start()
    try:
        buzzers = board.start(library.default_pins())
        patch = patches.preset(args.preset)
        if patch is None:
            sys.exit("No preset called " + args.preset)
        board.send([patches.sound_line(patch)])
        print("Sound:", args.preset, patches.sound_line(patch))
        for name in args.songs:
            song = library.get(name)
            if song is None or song.error:
                print(name, ": cannot load", song.error if song else "")
                continue
            board.send(["X", "M 1"])
            sent = play(board, song, buzzers)
            time.sleep(0.3)
            board.send(["X", "M 0"])
            count = int(board.wait_line("M ", 5).split()[1])
            got = []
            while len(got) < count:
                got += [int(x) / 1000 for x in board.wait_line("m ", 5).split()[1:]]
            board.wait_line("M end", 5)
            n = min(len(got), len(sent))
            # Events with the same timeline time (a chord) are sent one after
            # another. Look at when each group starts, and how long it takes.
            groups = {}
            for i in range(n):
                groups.setdefault(sent[i], []).append(got[i])
            x = sorted(groups)
            first = [groups[t][0] - groups[x[0]][0] - (t - x[0]) for t in x]
            spans = sorted(max(g) - min(g) for g in groups.values())
            sizes = max(len(g) for g in groups.values())
            # The board's clock and the PC's do not run at exactly the same
            # rate. Take that steady drift out to see the jitter itself.
            mx, my = statistics.fmean(x), statistics.fmean(first)
            slope = (sum((a - mx) * (b - my) for a, b in zip(x, first)) /
                     sum((a - mx) ** 2 for a in x))
            jitter = sorted(b - my - slope * (a - mx) for a, b in zip(x, first))
            m = len(jitter)
            print("{:18s}{} {} events in {} groups, {:.0f} s".format(
                name, " (with load)" if args.load else "", n, m, song.length_ms / 1000))
            print("   start of each group vs schedule: 5%..95% {:+.1f}..{:+.1f} ms, "
                  "extremes {:+.1f}..{:+.1f} ms (clock rate differs {:+.0f} ppm)".format(
                      jitter[int(m * 0.05)], jitter[int(m * 0.95)], jitter[0], jitter[-1],
                      slope * 1e6))
            print("   time to deliver a group (up to {} events): median {:.1f} ms, "
                  "95% {:.1f} ms, worst {:.1f} ms{}".format(
                      sizes, statistics.median(spans), spans[int(m * 0.95)], spans[-1],
                      "" if count == len(sent) else "  [board saw {} of {}]".format(count, len(sent))))
    finally:
        stop.set()
        board.send([patches.sound_line(patches.DEFAULT)])
        board.close()


if __name__ == "__main__":
    main()
