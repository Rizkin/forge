"""The HTTP server behind `bin/ui`: 127.0.0.1 only, static files from ui/ plus the JSON endpoints in uidata.py and uiwrite.py.

GET reads. The POST endpoints write: /api/command and /api/task/fields (uiwrite.py), and the editors' /api/orchestration, /api/orchestration/decide,
/api/roles, /api/roles/decide and /api/prompt (uiedit.py). A POST needs the Host header to be this server's own
address (DNS rebinding), an Origin that is the UI's own page, and the per-start token this server embeds in the page it serves (a page on
another site can send neither); every other method, and POST anywhere else, answers 405. The log has the method, path and status of
each request, nothing else.
"""
import hmac, json, os, secrets, signal, socket, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer  # noqa: F401
from urllib.parse import parse_qs, unquote, urlsplit

from . import common, events, uidata, uiedit, uillm, uiwrite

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
        if name in ("skills/search", "skills/role"):
            arg = one("q" if name == "skills/search" else "name")
            if not arg or len(arg) > 200:
                return 400, {"error": ("q" if name == "skills/search" else "name") + "= is required (at most 200 characters)"}
            return 200, (uidata.skills_search if name == "skills/search" else uidata.skills_role)(ctx, arg, one("top"))
        if name == "prompt":
            if not one("project") or not one("node"):
                return 400, {"error": "project= and node= are required"}
            return 200, uidata.prompt(ctx, one("project"), one("node"))
        if name == "llm":
            return 200, uillm.status(ctx)
        if name in ("gates", "command"):
            if not one("project"):
                return 400, {"error": "project= is required"}
            if name == "gates":
                return 200, uiwrite.gates(ctx, one("project"))
            return uiwrite.command_result(ctx, one("project"), one("id"))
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


MAX_BODY = 65536
POSTS = {"/api/command": ("command", uiwrite.command), "/api/task/fields": ("task.fields", uiwrite.fields),
         "/api/orchestration": ("orchestration", uiedit.orchestration), "/api/orchestration/decide": ("orchestration.decide", uiedit.orch_decide),
         "/api/roles": ("roles", uiedit.roles), "/api/roles/decide": ("roles.decide", uiedit.roles_decide), "/api/prompt": ("prompt", uiedit.prompt),
         "/api/llm/rollback": ("llm.rollback", uillm.rollback), "/api/llm/deep": ("llm.deep", uillm.deep)}


def make_handler(ctx, ui_dir, port, token):
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    allowed_origins = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}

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

        def _linger(self):
            """After an early refusal, read and drop what the client is still sending (at most 1 MB, 1 s): closing with unread data resets the
            connection under the answer, and a client that is mid-upload then never sees the 413."""
            try:
                self.connection.shutdown(socket.SHUT_WR)
                self.connection.settimeout(1.0)
                left = 1 << 20
                while left > 0:
                    chunk = self.connection.recv(65536)
                    if not chunk:
                        break
                    left -= len(chunk)
            except OSError:
                pass

        def _refuse_method(self):
            self._send(405, json.dumps({"error": "GET only here; the two write endpoints take POST"}).encode(), "application/json", [("Allow", "GET")])

        do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_HEAD = _refuse_method

        def do_POST(self):
            path = unquote(urlsplit(self.path).path)
            if path not in POSTS:
                return self._refuse_method()
            what, fn = POSTS[path]

            def refuse(code, why):
                uidata.activity_append("write", what, "refused: " + why)
                self._json(code, {"error": "refused: " + why})
                self._linger()
            if self.headers.get("Host", "") not in allowed_hosts:
                return refuse(403, "host")
            if self.headers.get("Origin", "") not in allowed_origins:
                return refuse(403, "origin")
            if not hmac.compare_digest(self.headers.get("X-Forge-Token", "").encode(), token.encode()):
                return refuse(403, "token")
            if not self.headers.get("Content-Type", "").startswith("application/json"):
                return refuse(415, "content type")
            try:
                n = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return refuse(400, "length")
            if n > MAX_BODY:
                return refuse(413, "too large")
            try:
                body = json.loads(self.rfile.read(n) or b"null")
            except ValueError:
                return refuse(400, "not json")
            if not isinstance(body, dict):
                return refuse(400, "body must be an object")
            try:
                code, obj = fn(ctx, body)
            except Exception as ex:
                common.log_error(f"ui write {what}", ex)
                code, obj = 500, {"error": "internal error (logged)"}
            self._json(code, obj)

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
            if rel == "index.html":
                body = body.replace(b"__FORGE_TOKEN__", token.encode())
            self._send(200, body, TYPES.get(os.path.splitext(full)[1].lower(), "application/octet-stream"))

    return Handler


def make_server(port, cfg=None, ui_dir=None, now=None, fetch=None):
    ctx = uidata.Ctx(cfg, now=now, fetch=fetch)
    srv = ThreadingHTTPServer(("127.0.0.1", port), BaseHTTPRequestHandler)
    srv.token = secrets.token_urlsafe(32)  # new at every start; only the page this server serves carries it
    srv.RequestHandlerClass = make_handler(ctx, os.path.realpath(ui_dir or UI_DIR), srv.server_port, srv.token)  # port 0 is only known once bound
    srv.daemon_threads = True
    srv.ctx = ctx
    return srv


def serve(port, cfg=None, ui_dir=None):
    srv = make_server(port, cfg, ui_dir)
    port = srv.server_port
    uidata.activity_append("server.start", f"port {port}")
    signal.signal(signal.SIGTERM, lambda *a: threading.Thread(target=srv.shutdown, daemon=True).start())
    print(f"forge ui: http://127.0.0.1:{port}/  (Ctrl-C to stop)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        uidata.activity_append("server.stop", f"port {port}")
