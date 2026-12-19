"""Buzzer Studio.

    python -m app              the desktop app, in its own window
    python -m app --browser    the same page in the default browser
    python -m app --headless   no window; open http://127.0.0.1:8765/ yourself
"""
import argparse
import ctypes
import os
import sys
import threading
import traceback
import webbrowser

from . import window
from .engine import Engine, Watcher
from .server import Server
from .settings import ROOT, Settings
from .songs import Library

LOG = os.path.join(ROOT, "buzzer_studio.log")


def log_error():
    """Started from the shortcut there is no console: keep errors in a file"""
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            traceback.print_exc(file=f)
    except OSError:
        pass
    traceback.print_exc()


def main():
    ap = argparse.ArgumentParser(prog="python -m app", description="Buzzer Studio")
    how = ap.add_mutually_exclusive_group()
    how.add_argument("--browser", action="store_true",
                     help="show the page in the default browser instead of a window")
    how.add_argument("--headless", "--no-browser", action="store_true",
                     help="serve the page only")
    ap.add_argument("--port", type=int, help="local port of the page (default 8765)")
    args = ap.parse_args()

    use_window = not args.browser and not args.headless
    if use_window and not window.available():
        print("pywebview is not installed; using the browser instead.")
        use_window = False
        args.browser = True

    settings = Settings()
    port = args.port or settings["http_port"]
    url = "http://127.0.0.1:{}/".format(port)

    engine = Engine(settings, Library(settings["music_board"]))
    done = threading.Event()

    def shutdown():
        """Every way out comes through here: silence the board first"""
        if done.is_set():
            return
        done.set()
        watcher.stop()
        engine.stop()
        server.closing.set()
        server.shutdown()
        window.close()

    try:
        server = Server(port, engine, on_quit=shutdown)
    except OSError:
        # Already running: show that copy instead of starting a second
        if not window.focus_existing() and not args.headless:
            webbrowser.open(url)
        print("Buzzer Studio is already running at", url)
        return 0

    watcher = Watcher(engine)

    # Closing a console window must also silence the buzzers. Windows gives
    # the handler about five seconds.
    handler_type = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)

    def on_console_event(event):
        shutdown()
        return 0

    console_handler = handler_type(on_console_event)
    ctypes.windll.kernel32.SetConsoleCtrlHandler(console_handler, 1)

    engine.start()
    watcher.start()
    print("Buzzer Studio is running at", url)
    try:
        if use_window:
            threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.25},
                             name="server", daemon=True).start()
            window.run(url)             # returns when the window is closed
        else:
            print("Press Ctrl+C to stop.")
            if args.browser:
                webbrowser.open(url)
            server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    except Exception:
        log_error()
    finally:
        threading.Thread(target=shutdown, daemon=True).start()
        done.wait(6)
        engine.stop()
    print("Stopped.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        log_error()
        sys.exit(1)
