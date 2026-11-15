"""The HTTP server behind `bin/ui`: GET only, 127.0.0.1 only, static files from ui/ plus the JSON endpoints in uidata.py.

Slice 1 is read-only: every method but GET answers 405. The Host header must be this server's own address (a page on another site
cannot reach it through DNS rebinding). The log has the method, path and status of each request, nothing else.
"""
import json, os, signal, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer  # noqa: F401
from urllib.parse import parse_qs, unquote, urlsplit

from . import common, events, uidata

UI_DIR = os.path.join(common.FORGE, "ui")
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".wav": "audio/wav",
         ".svg": "image/svg+xml", ".json": "application/json", ".png": "image/png", ".ico": "image/x-icon", ".txt": "text/plain; charset=utf-8"}
CSP = "default-src 'self'; img-src 'self' data:; media-src 'self'; connect-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'"
_LOG_LOCK = threading.Lock()


def log_path():
    return os.path.join(events._state_root(), "ui", "server.log")


def _log(line):
    try:
        os.makedirs(os.path.dirname(log_path()), exist_ok=True)
        with _LOG_LOCK, open(log_path(), "a") as f:
            f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {line}\n")
    except OSError:
        pass


def api(ctx, path, q):
    """(status, object) for a GET on /api/<name>."""
    one = lambda k: (q.get(k) or [None])[0]  # noqa: E731
    name = path[len("/api/"):]
    try:
        if name == "projects":
            return 200, uidata.projects(ctx)
        if name == "activity":
            return 200, uidata.activity(ctx, one("project"))
        if name == "skill":
            return 200, uidata.skill(ctx, one("key"))
        project = one("project")
        if name in ("board", "live", "roles", "history", "orchestration", "task"):
            if not project:
                return 400, {"error": "project= is required"}
            if name == "task":
                if not one("id"):
                    return 400, {"error": "id= is required"}
                return 200, uidata.task(ctx, project, one("id"))
            if name == "orchestration":
                return 200, uidata.orchestration(ctx, project, one("task"))
            return 200, getattr(uidata, name)(ctx, project)
        return 404, {"error": "no such endpoint"}
    except uidata.NotFound as ex:
        return 404, {"error": str(ex)}
    except ValueError as ex:
        return 409, {"error": str(ex)}
    except Exception as ex:
        common.log_error(f"ui {name}", ex)
        return 500, {"error": "internal error (logged)"}


def make_handler(ctx, ui_dir, port):
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        server_version = "forge-ui"
        protocol_version = "HTTP/1.0"

        def log_message(self, fmt, *args):
            pass

        def _send(self, code, body, ctype, extra=()):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", CSP)
            for k, v in extra:
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)
            _log(f"{self.command} {urlsplit(self.path).path} {code}")

        def _json(self, code, obj):
            self._send(code, json.dumps(obj).encode(), "application/json")

        def _refuse_method(self):
            self._send(405, json.dumps({"error": "read-only in this slice: GET only"}).encode(), "application/json", [("Allow", "GET")])

        do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_HEAD = _refuse_method

        def do_GET(self):
            if self.headers.get("Host", "") not in allowed_hosts:
                return self._json(403, {"error": "wrong Host header"})
            parts = urlsplit(self.path)
            path = unquote(parts.path)
            if path.startswith("/api/"):
                code, obj = api(ctx, path, parse_qs(parts.query))
                return self._json(code, obj)
            rel = "index.html" if path in ("", "/") else path.lstrip("/")
            full = os.path.realpath(os.path.join(ui_dir, rel))
            if not common.inside(full, ui_dir) or not os.path.isfile(full) or os.path.basename(full).startswith("."):
                return self._json(404, {"error": "not found"})
            with open(full, "rb") as f:
                body = f.read()
            self._send(200, body, TYPES.get(os.path.splitext(full)[1].lower(), "application/octet-stream"))

    return Handler


def make_server(port, cfg=None, ui_dir=None, now=None, fetch=None):
    ctx = uidata.Ctx(cfg, now=now, fetch=fetch)
    srv = ThreadingHTTPServer(("127.0.0.1", port), BaseHTTPRequestHandler)
    srv.RequestHandlerClass = make_handler(ctx, os.path.realpath(ui_dir or UI_DIR), srv.server_port)  # port 0 is only known once bound
    srv.daemon_threads = True
    srv.ctx = ctx
    return srv


def serve(port, cfg=None, ui_dir=None):
    srv = make_server(port, cfg, ui_dir)
    port = srv.server_port
    uidata.activity_append("server.start", f"port {port}")
    signal.signal(signal.SIGTERM, lambda *a: threading.Thread(target=srv.shutdown, daemon=True).start())
    print(f"forge ui: http://127.0.0.1:{port}/  (read-only; Ctrl-C to stop)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        uidata.activity_append("server.stop", f"port {port}")
