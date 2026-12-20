"""The web server: the page, its commands and the live state stream.

Standard library only. Server threads never touch the board; they call the
engine and read its snapshot.
"""
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import controls, patches
from .engine import EngineError

WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
}
STREAM_INTERVAL = 0.1       # state is pushed at most 10 times a second
KEEP_ALIVE = 10.0


class Server(ThreadingHTTPServer):
    allow_reuse_address = False     # a second copy must fail to start
    daemon_threads = True

    def __init__(self, port, engine, on_quit=None):
        ThreadingHTTPServer.__init__(self, ("127.0.0.1", port), Handler)
        self.engine = engine
        self.on_quit = on_quit
        self.closing = threading.Event()
        port = self.server_address[1]
        self.hosts = {"127.0.0.1:{}".format(port), "localhost:{}".format(port)}
        self.origins = {"http://" + h for h in self.hosts}
        self.url = "http://127.0.0.1:{}/".format(port)


class Handler(BaseHTTPRequestHandler):
    server_version = "BuzzerStudio"

    def log_message(self, format, *args):
        pass

    # --- helpers ---------------------------------------------------------

    def _json(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _host_ok(self):
        """Refuse requests addressed to any other name: that stops a web
        page elsewhere from reaching this server through a DNS trick."""
        if self.headers.get("Host", "") in self.server.hosts:
            return True
        self._json(403, {"error": "Wrong host."})
        return False

    # --- GET: never changes anything -------------------------------------

    def do_GET(self):
        if not self._host_ok():
            return
        path = self.path.split("?")[0]
        if path in STATIC:
            name, ctype = STATIC[path]
            with open(os.path.join(WEB, name), "rb") as f:
                data = f.read()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
        elif path == "/api/songs":
            engine = self.server.engine
            songs = [s.info(len(engine.pins)) for s in engine.library.songs()]
            self._json(200, {"songs": songs, "error": engine.library.error})
        elif path == "/api/patches":
            self._json(200, {"presets": patches.PRESETS, "ranges": patches.RANGES,
                             "modes": patches.MODES, "chords": list(patches.CHORDS),
                             "knobs": list(controls.KNOBS)})
        elif path == "/events":
            self._stream()
        else:
            self._json(404, {"error": "Not found."})

    def _stream(self):
        """Server-sent events: the latest state whenever it changes. Only
        the latest is ever sent, so a slow page cannot build up a backlog."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        last = None
        last_write = 0.0
        try:
            while not self.server.closing.is_set():
                text = json.dumps(self.server.engine.snapshot(), separators=(",", ":"))
                now = time.monotonic()
                if text != last:
                    self.wfile.write(b"data: " + text.encode() + b"\n\n")
                    self.wfile.flush()
                    last, last_write = text, now
                elif now - last_write > KEEP_ALIVE:
                    self.wfile.write(b": keep-alive\n\n")
                    self.wfile.flush()
                    last_write = now
                time.sleep(STREAM_INTERVAL)
        except (ConnectionError, OSError):
            pass                    # the page was closed

    # --- POST: commands ---------------------------------------------------

    def do_POST(self):
        if not self._host_ok():
            return
        # Only our own page may send commands, and only as JSON, which a
        # form on another website cannot produce.
        if self.headers.get("Origin", "") not in self.server.origins:
            return self._json(403, {"error": "Wrong origin."})
        if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
            return self._json(415, {"error": "JSON only."})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length) or b"{}") if length <= 65536 else None
        except ValueError:
            body = None
        if not isinstance(body, dict):
            return self._json(400, {"error": "Bad request."})

        engine = self.server.engine
        path = self.path.split("?")[0]
        try:
            if path == "/api/mode":
                result = engine.call("mode", mode=body.get("mode"))
            elif path == "/api/song":
                result = engine.call("song", action=body.get("action"),
                                     name=str(body.get("name", "")))
            elif path == "/api/patch":
                result = engine.call("patch", preset=body.get("preset"),
                                     values=body.get("values"))
            elif path == "/api/preset":
                result = engine.call("preset", action=body.get("action"),
                                     name=str(body.get("name", "")))
            elif path == "/api/controls":
                result = engine.call("controls", learn=body.get("learn"),
                                     clear=body.get("clear"), reset=body.get("reset") is True,
                                     knob_mode=body.get("knob_mode"))
            elif path == "/api/settings":
                result = engine.call("pins", pins=body.get("pins"))
            elif path == "/api/test-pin":
                result = engine.call("test_pin", pin=body.get("pin"))
            elif path == "/api/board":
                result = engine.call("board", action=body.get("action"))
            elif path == "/api/quit":
                self._json(200, {})
                if self.server.on_quit:
                    threading.Thread(target=self.server.on_quit, daemon=True).start()
                return
            else:
                return self._json(404, {"error": "Not found."})
        except EngineError as e:
            return self._json(409, {"error": str(e)})
        except Exception as e:                # a bug: say so, do not hang up
            return self._json(500, {"error": "{}: {}".format(type(e).__name__, e)})
        self._json(200, result or {})
