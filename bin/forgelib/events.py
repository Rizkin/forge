"""Forge event layer: spans and points, written to a local spool first. Standard library only; fails open.

    with events.span("step.build", project=P, task=T, attrs={"tier": 2}) as s:
        s.set(exit_code=0, outcome="pass")
    events.point("quota.limit_hit", project=P, task=T, attrs={"route": "cli:claude"})
    events.heartbeat(span_id, project=P, task=T)

Records go to $FORGE_STATE_DIR/events/<project>/<task>.jsonl (mode 600), one JSON object per line:
{"v":1, "type":"start"|"end"|"point"|"heartbeat", "ts", "trace_id", "span_id", "parent_id", "name", "project", "task", "attrs"}.
bin/obs reads the spool and ships it. Nothing here touches the network.

Privacy: attributes pass an allowlist (ATTRS). A key not on it, or a value that is not a number, a fixed-vocabulary word or a short
identifier, is dropped and counted in errors.log (the key, never the value). No prompt, completion, diff, file, test output or
command argument can be written. Free text becomes a class first (error_class, first_word).
"""
import contextlib, hashlib, json, math, os, re, threading, time, uuid
from . import common, ledger

V = 1
STALE_S = 600
IDENT = re.compile(r"^[A-Za-z0-9._:/@-]{1,80}$")

NUM = "num"
ID = "id"

OUTCOMES = frozenset({"pass", "fail", "error", "resumed", "fallthrough", "incomplete", "infra", "ready", "stopped", "done",
                      "relaunched", "escalated", "hard", "killed", "timeout", "skipped", "running"})
LIMITS = frozenset({"turns", "time", "idle", "none"})
VERDICTS = frozenset({"pass", "fail", "unparsed"})
ERROR_CLASSES = ("rate_limit", "auth", "balance", "timeout", "unknown")
REASONS = frozenset({"slot", "blocker", "needs_user", "paused", "drained", "stopped", "error", "run_end", "idle", "orphan",
                     "usage_limit", "overall", "start_silence", "infra", "checks_failed", "killed", "relaunch", "timeout"})
KINDS = frozenset({"CHAIN", "LLM", "TOOL"})

ATTRS = {
    "tier": NUM, "work_class": ID, "status": ID, "route": ID, "model": ID, "attempt": NUM, "fix_round": NUM, "turns": NUM,
    "exit_code": NUM, "outcome": OUTCOMES, "tokens_in": NUM, "tokens_out": NUM, "cache_read": NUM, "cache_write": NUM,
    "limit": LIMITS, "tool": ID, "cmd": ID, "ok": NUM, "passed": NUM, "reviewer": ID, "seconds": NUM, "fix_required": NUM,
    "blockers": NUM, "majors": NUM, "minors": NUM, "deferred": NUM, "loop": NUM, "iteration": NUM, "learnings": NUM,
    "verdict": VERDICTS, "stage": ID, "node": ID, "binary": ID, "lane": NUM, "task_id": ID, "reason": REASONS,
    "error_class": frozenset(ERROR_CLASSES), "decision": ID, "reset_at": ID,
    "openinference.span.kind": KINDS, "llm.model_name": ID, "llm.provider": ID,
    "llm.token_count.prompt": NUM, "llm.token_count.completion": NUM, "llm.token_count.total": NUM,
    "forge.running": NUM, "forge.stale": NUM, "forge.hb": NUM, "forge.supersedes": ID, "forge.reason": REASONS,
    "forge.count": NUM, "forge.cmd": ID, "forge.run_id": ID, "forge.backfill": NUM,
}

_tls = threading.local()


def _stack():
    if not hasattr(_tls, "s"):
        _tls.s = []
    return _tls.s


def _ok_value(kind, v):
    if kind == NUM:
        return isinstance(v, bool) or (isinstance(v, (int, float)) and math.isfinite(v))
    if not isinstance(v, str):
        return False
    if kind == ID:
        return bool(IDENT.match(v)) and common.redact(v) == v
    return v in kind


def sanitize(attrs):
    """(clean attrs, dropped key names). The only gate between a caller's data and the spool."""
    clean, dropped = {}, []
    for k, v in (attrs or {}).items():
        kind = ATTRS.get(k)
        if kind is not None and _ok_value(kind, v):
            clean[k] = v
        else:
            dropped.append(k if isinstance(k, str) and IDENT.match(k) else "<bad key>")
    if dropped:
        common.log_error("events.drop", f"attribute(s) not allowed: {', '.join(dropped)}")
    return clean, dropped


_CLASS = [("balance", re.compile(r"insufficient balance|top up|use balance|credit", re.I)),
          ("auth", re.compile(r"unauthori[sz]ed|invalid api key|authentication|forbidden|\b401\b|\b403\b", re.I)),
          ("rate_limit", re.compile(r"\b429\b|rate.?limit|usage limit|limit reached|quota|too many requests", re.I)),
          ("timeout", re.compile(r"timeout|timed out|\bhung\b|\bidle\b", re.I))]


def error_class(text):
    """A fixed class for an error text. The text itself never leaves the caller."""
    t = str(text or "")
    for name, rx in _CLASS:
        if rx.search(t):
            return name
    return "unknown"


_WORD = re.compile(r"^[A-Za-z0-9._+-]{1,40}$")
_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def first_word(cmd):
    """The program name of a shell command (`pytest`, `git`, `uv`), or "other". Never an argument or an env assignment."""
    for tok in str(cmd or "").split():
        if _ASSIGN.match(tok):
            continue
        w = os.path.basename(tok)
        return w if _WORD.match(w) else "other"
    return "other"


def _state_root():
    return os.path.expanduser(os.environ.get("FORGE_STATE_DIR", "~/.local/state/forge"))


def _ident(v):
    return v if isinstance(v, str) and IDENT.match(v) and common.redact(v) == v else "_"


def spool_path(project, task):
    return os.path.join(_state_root(), "events", ledger.safe(project), ledger.safe(task) + ".jsonl")


def _write(project, task, rec):
    """Append one record. Fail-open: every problem goes to errors.log."""
    try:
        base = _state_root()
        if common.in_git_worktree(base):
            raise PermissionError("events spool refuses to write inside a git worktree")
        p = spool_path(project, task)
        root = os.path.dirname(p)
        try:
            if common.inside(root, common.vault_forge(common.load_cfg())):
                raise PermissionError("events spool refuses to write inside the vault")
        except (FileNotFoundError, KeyError):
            pass
        os.makedirs(root, exist_ok=True)
        line = json.dumps(rec, separators=(",", ":"), allow_nan=False)
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a") as f:
            f.write(line + "\n")
    except Exception as ex:
        common.log_error("events.write", ex)


def _current(project, task):
    cur = common.read_json(os.path.join(_state_root(), "current.json"), {})
    return cur if isinstance(cur, dict) and cur.get("project") == project and cur.get("task") == task and cur.get("started") else None


def run_id(project, task, run=None):
    if run:
        return str(run)
    if os.environ.get("FORGE_TRACE_RUN"):
        return os.environ["FORGE_TRACE_RUN"]
    cur = _current(project, task)
    return str(cur["started"]) if cur else ""


def trace_id_for(project, task, run=None):
    return hashlib.sha256(f"{project}:{task}:{run_id(project, task, run)}".encode()).hexdigest()[:32]


def root_span_id(project, task, run=None):
    """The Task run's root span: the same id in every process, so telemetry start and end close one span."""
    return hashlib.sha256(f"{trace_id_for(project, task, run)}:task".encode()).hexdigest()[:16]


def _new_id():
    return uuid.uuid4().hex[:16]


class Span:
    def __init__(self, name, project, task, trace_id, span_id, parent_id, run=None, pid=None):
        self.name, self.project, self.task, self.trace_id, self.id, self.parent_id = name, project, task, trace_id, span_id, parent_id
        self.run, self.pid, self.ended, self._end_attrs, self._hb = run, pid, False, {}, None

    def _rec(self, typ, ts, attrs):
        r = {"v": V, "type": typ, "ts": ts if ts is not None else round(time.time(), 3), "trace_id": self.trace_id, "span_id": self.id,
             "parent_id": self.parent_id, "name": self.name, "project": self.project, "task": self.task, "attrs": attrs}
        if typ == "start" and self.pid:
            r["pid"] = self.pid
        return r

    def set(self, **kw):
        try:
            self._end_attrs.update(sanitize(kw)[0])
        except Exception as ex:
            common.log_error("events.set", ex)
        return self

    def env(self):
        """Env for a child process, so its spans nest under this one."""
        return {"FORGE_PARENT_SPAN": self.id}

    def heartbeat(self, min_interval=60):
        """Mark the span alive. Returns True when a record was written (at most one per min_interval seconds)."""
        try:
            now = time.monotonic()
            if self._hb is not None and now - self._hb < min_interval:
                return False
            self._hb = now
            _write(self.project, self.task, self._rec("heartbeat", None, {}))
            return True
        except Exception as ex:
            common.log_error("events.heartbeat", ex)
            return False

    def end(self, ts=None, **kw):
        if self.ended:
            return
        self.ended = True
        try:
            self.set(**kw)
            _write(self.project, self.task, self._rec("end", ts, self._end_attrs))
        except Exception as ex:
            common.log_error("events.end", ex)


def start(name, project=None, task=None, attrs=None, parent=None, span_id=None, run=None, ts=None, pid=True):
    """Open a span now (or at ts) and return it. Close it with .end(). Never raises."""
    try:
        if project is None or task is None:
            p, t, _ = ledger.context(project, task)
            project, task = project or p, task or t
        project, task = _ident(project), _ident(task)
        trace = trace_id_for(project, task, run)
        pid_ = parent.id if isinstance(parent, Span) else parent
        if not pid_ and _stack():
            pid_ = _stack()[-1].id
        if not pid_:
            pid_ = os.environ.get("FORGE_PARENT_SPAN") or None
        if not pid_ and name != "task" and run is None and not os.environ.get("FORGE_TRACE_RUN") and _current(project, task):
            pid_ = root_span_id(project, task)
        s = Span(name, project, task, trace, span_id or _new_id(), pid_ if isinstance(pid_, str) and IDENT.match(pid_) else None,
                 run=run, pid=os.getpid() if pid else None)
        _write(project, task, s._rec("start", ts, sanitize(attrs)[0]))
        return s
    except Exception as ex:
        common.log_error("events.start", ex)
        return Span(name, "_", "_", "0" * 32, _new_id(), None)


@contextlib.contextmanager
def span(name, project=None, task=None, attrs=None, parent=None, span_id=None, run=None):
    s = start(name, project, task, attrs, parent, span_id, run)
    _stack().append(s)
    try:
        yield s
    except SystemExit as ex:
        if ex.code not in (0, None):
            s._end_attrs.setdefault("outcome", "error")
        raise
    except BaseException:
        s._end_attrs.setdefault("outcome", "error")
        raise
    finally:
        with contextlib.suppress(ValueError):
            _stack().remove(s)
        s.end()


def point(name, project=None, task=None, attrs=None, parent=None, ts=None):
    """An instant event."""
    try:
        if project is None or task is None:
            p, t, _ = ledger.context(project, task)
            project, task = project or p, task or t
        project, task = _ident(project), _ident(task)
        pid_ = parent.id if isinstance(parent, Span) else parent
        if not pid_ and _stack():
            pid_ = _stack()[-1].id
        pid_ = pid_ or os.environ.get("FORGE_PARENT_SPAN") or None
        _write(project, task, {"v": V, "type": "point", "ts": ts if ts is not None else round(time.time(), 3),
                               "trace_id": trace_id_for(project, task), "span_id": _new_id(),
                               "parent_id": pid_ if isinstance(pid_, str) and IDENT.match(pid_) else None,
                               "name": name, "project": project, "task": task, "attrs": sanitize(attrs)[0]})
    except Exception as ex:
        common.log_error("events.point", ex)


def finish(span_id, project=None, task=None, attrs=None, ts=None):
    """Close a span opened by another process (bin/obs span-end). The end record carries the id; the shipper pairs it with the start."""
    try:
        if project is None or task is None:
            p, t, _ = ledger.context(project, task)
            project, task = project or p, task or t
        project, task = _ident(project), _ident(task)
        _write(project, task, {"v": V, "type": "end", "ts": ts if ts is not None else round(time.time(), 3),
                               "trace_id": trace_id_for(project, task), "span_id": _ident(span_id), "parent_id": None, "name": None,
                               "project": project, "task": task, "attrs": sanitize(attrs)[0]})
    except Exception as ex:
        common.log_error("events.finish", ex)


def heartbeat(span_id, project=None, task=None):
    """Mark a running span alive from outside the process that opened it."""
    try:
        if project is None or task is None:
            p, t, _ = ledger.context(project, task)
            project, task = project or p, task or t
        project, task = _ident(project), _ident(task)
        _write(project, task, {"v": V, "type": "heartbeat", "ts": round(time.time(), 3), "trace_id": trace_id_for(project, task),
                               "span_id": _ident(span_id), "parent_id": None, "name": None, "project": project, "task": task, "attrs": {}})
    except Exception as ex:
        common.log_error("events.heartbeat", ex)
