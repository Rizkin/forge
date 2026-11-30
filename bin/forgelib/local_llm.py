"""Local chores route: small text jobs go to a local Ollama model first, then Haiku, then a plain template.

    value, route = local_llm.chore("error_label", prompt, schema=SCHEMA, validate=check, template=None)
    res = local_llm.run(...)      # same call, with Haiku usage for the ledger: res.value, res.route, res.usage, res.text, res.rc, res.err

route is "local", "haiku" or "template". Never used for gates, review, verify, escalation or the G3 scan (E9): a test lists the
only files allowed to import this module. Standard library only; every failure falls through, nothing here raises.

Privacy: the model.call span carries names and numbers only. The decision log (decisions.jsonl) is the one place prompt and answer
text is kept; it is redacted first, mode 600, kept to the last DECISIONS_MAX rows, and nothing ships or reads it but the review jobs.
"""
import fcntl, ipaddress, json, os, re, time, urllib.error, urllib.parse, urllib.request
from zoneinfo import ZoneInfo
from dataclasses import dataclass, field
from . import common, events, ledger

DEFAULT_URL = "http://127.0.0.1:11434"
DECISIONS_MAX = 5000
INPUT_CAP = 4000
OUTPUT_CAP = 2000
MAX_EXAMPLES = 6
RESPONSE_MAX = 65536
OUTPUT_TOKENS = 512
NAME = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
TEMPLATES = os.path.join(common.FORGE, "templates", "local_llm")


@dataclass
class Result:
    value: object = None
    route: str = "template"
    usage: list = field(default_factory=list)  # Haiku token rows, for the ledger
    text: str = ""                              # Haiku reply text
    rc: int = 0                                 # Haiku exit code
    err: str = ""
    haiku_called: bool = False
    seconds: float = 0.0
    model: str = ""


@dataclass
class _Local:
    reached: bool = False   # the server answered with a body
    ok: bool = False        # that answer parsed and passed the check
    value: object = None
    raw: str = ""
    check: dict = field(default_factory=lambda: {"result": "fail", "rule": "unreached"})
    seconds: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0


# settings and the prompt store

def settings(cfg=None):
    """[local_llm] with defaults. A missing section means disabled, so the route is off until the config says otherwise."""
    if cfg is None:
        try:
            cfg = common.load_cfg()
        except Exception:
            cfg = {}
    s = cfg.get("local_llm") if isinstance(cfg, dict) else None
    if not isinstance(s, dict):
        return {"enabled": False}
    try:
        timeout = float(s.get("timeout_s", 20))
    except (TypeError, ValueError):
        timeout = 20.0
    try:
        url = local_url(str(s.get("url") or DEFAULT_URL))
    except (ValueError, TypeError):
        return {"enabled": False}
    return {"enabled": bool(s.get("enabled", True)), "url": url,
            "model": str(s.get("model") or "lfm3"), "keep_alive": s.get("keep_alive", "30m"), "timeout_s": timeout}


def local_url(value):
    u = urllib.parse.urlsplit(value)
    try:
        local = ipaddress.ip_address(u.hostname or "").is_loopback
    except ValueError:
        local = False
    if (not local or u.scheme not in ("http", "https") or u.username is not None or u.password is not None
            or u.query or u.fragment or u.path not in ("", "/")):
        raise ValueError("local_llm.url must be a literal loopback HTTP(S) origin")
    if u.port is not None and not 1 <= u.port <= 65535:
        raise ValueError("invalid local port")
    return value.rstrip("/")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.URLError("local model redirects are refused")


def _local_json(url, timeout, body=None):
    # Validate the origin for every call, even when a caller passes settings directly.
    u = urllib.parse.urlsplit(url)
    local_url(urllib.parse.urlunsplit((u.scheme, u.netloc, "", "", "")))
    if u.path not in ("/api/chat", "/api/tags") or u.query or u.fragment:
        raise ValueError("unexpected local model endpoint")
    if not 0 < timeout <= 120:
        raise ValueError("local timeout must be in (0, 120]")
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    deadline = time.monotonic() + timeout
    with opener.open(req, timeout=timeout) as response:
        chunks, size = [], 0
        read = getattr(response, "read1", response.read)
        while True:
            if time.monotonic() >= deadline:
                raise TimeoutError("local model call deadline exceeded")
            chunk = read(min(8192, RESPONSE_MAX + 1 - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
            if size > RESPONSE_MAX:
                raise ValueError("local model response too large")
        if time.monotonic() >= deadline:
            raise TimeoutError("local model call deadline exceeded")
    return json.loads(b"".join(chunks))


def _state_root():
    return os.path.expanduser(os.environ.get("FORGE_STATE_DIR", "~/.local/state/forge"))


def _read_prompt(path):
    try:
        with open(path) as f:
            p = json.load(f)
    except Exception:
        return None
    if not isinstance(p, dict) or not isinstance(p.get("system"), str):
        return None
    ex = [e for e in p.get("examples") or [] if isinstance(e, dict) and isinstance(e.get("input"), str) and isinstance(e.get("output"), str)]
    return {"version": p.get("version"), "system": p["system"], "examples": ex[:MAX_EXAMPLES],
            "schema": p.get("schema") if isinstance(p.get("schema"), dict) else None}


def load_prompt(name):
    """The chore's live prompt: the state folder's active version if it loads, else Forge's templates/local_llm/<name>.json (v1)."""
    none = {"version": None, "system": None, "examples": [], "schema": None}
    if not isinstance(name, str) or not NAME.match(name):
        return none
    base = os.path.join(_state_root(), "local_llm", "prompts", name)
    try:
        with open(os.path.join(base, "active.json")) as f:
            n = int(json.load(f)["version"])
        p = _read_prompt(os.path.join(base, f"v{n}.json"))
        if p:
            p["version"] = n
            return p
    except Exception:
        pass
    return _read_prompt(os.path.join(TEMPLATES, name + ".json")) or none


def _messages(stored, prompt):
    msgs = [{"role": "system", "content": stored["system"]}] if stored["system"] else []
    for e in stored["examples"]:
        msgs += [{"role": "user", "content": e["input"]}, {"role": "assistant", "content": e["output"]}]
    return msgs + [{"role": "user", "content": prompt}]


# the checks, one per chore. Each returns True, or a short rule name when the answer is not acceptable.

HH_MM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def check_lessons(value, **ctx):
    if not isinstance(value, str):
        return "not text"
    lines = [l for l in value.splitlines() if l.strip()]
    if not lines:
        return "empty"
    if len(lines) > 15:
        return "more than 15 lines"
    if sum(len(l) for l in lines) > 1500:  # G-07 L04: the stored prompt asks for short bullets
        return "too long"
    for line in lines:
        s = line.strip()
        if not s.startswith(("- ", "* ")):
            return "not a bullet"
        if len(s) > 400:
            return "bullet too long"
        if "```" in s or s.startswith(("- +++", "- ---", "- @@", "- diff --git", "* +++", "* ---", "* @@", "* diff --git")) or "diff --git" in s:
            return "code or patch text"
        if common.redact(s) != " ".join(s.split()):
            return "redact pass changes the text"
    return True


def check_error_label(value, **ctx):
    if not isinstance(value, dict):
        return "not an object"
    return True if value.get("class") in events.ERROR_CLASSES else "label not in ERROR_CLASSES"


def check_quota_reset(value, **ctx):
    if not isinstance(value, dict) or "reset" not in value:
        return "missing reset"
    r, zone = value["reset"], value.get("zone")
    if set(value) - {"reset", "zone"}:
        return "unexpected quota fields"
    if not (r is None or (isinstance(r, str) and HH_MM.fullmatch(r))):
        return "reset is not HH:MM"
    if zone is not None:
        if r is None or not isinstance(zone, str):
            return "invalid reset zone"
        try:
            ZoneInfo(zone)
        except (ValueError, KeyError):
            return "unknown reset zone"
    return True


def check_status_line(value, task=None, stage=None, fix_round=None, stale=None, state=None, **ctx):
    line = value.get("line") if isinstance(value, dict) else None
    if not isinstance(line, str) or not line.strip():
        return "no line"
    if common.redact(line) != line or any(q in line for q in ('"', "'", "\n", "\r", "“", "”", "‘", "’")):
        return "unsafe status text"
    if fix_round is not None and f"fix round {fix_round}" not in line:
        return "wrong fix round"
    if stale is True and "STALE" not in line:
        return "missing stale label"
    if stale is False and "STALE" in line:
        return "invented stale label"
    if re.search(r"\bapproved\b|\bpermission to merge\b", line, re.I):
        return "unsupported approval claim"
    if len(line) > 120:
        return "longer than 120 characters"
    if task and task not in line:
        return "does not name the task"
    if stage and stage not in line:
        return "does not name the stage"
    return True


def check_task_note_status(value, **ctx):
    if not isinstance(value, dict) or not value:
        return "not an object"
    if set(value) - {"stage", "progress"}:
        return "key not allowed"
    if any(not isinstance(v, str) or not v.strip() or len(v) > 120 for v in value.values()):
        return "bad value"
    return True


CHECKS = {"lessons_draft": check_lessons, "error_label": check_error_label, "quota_reset": check_quota_reset,
          "status_line": check_status_line, "task_note_status": check_task_note_status}


def _check(validate, value):
    """(result dict for the decision log, passed)."""
    if validate is None:
        return {"result": "pass", "rule": "none"}, True
    try:
        r = validate(value)
    except Exception:
        return {"result": "fail", "rule": "exception"}, False
    if r is True or r is None:
        return {"result": "pass", "rule": "ok"}, True
    return {"result": "fail", "rule": common.redact(r, 80) if isinstance(r, str) and r else "validate"}, False


# the local call

def _count(d, key):
    v = d.get(key)
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0


def _ask_local(s, prompt, schema, validate, stored):
    out = _Local()
    body = {"model": s["model"], "messages": _messages(stored, prompt), "stream": False, "think": False,
            "keep_alive": s["keep_alive"], "options": {"temperature": 0, "num_ctx": 8192, "num_predict": OUTPUT_TOKENS}}
    if schema:
        body["format"] = schema
    t0 = time.monotonic()
    try:
        d = _local_json(s["url"].rstrip("/") + "/api/chat", s["timeout_s"], body)
    except Exception:
        out.seconds = time.monotonic() - t0
        return out
    out.seconds = time.monotonic() - t0
    content = d.get("message", {}).get("content") if isinstance(d, dict) and isinstance(d.get("message"), dict) else None
    if not isinstance(content, str):
        out.check = {"result": "fail", "rule": "shape"}
        return out
    out.reached, out.raw = True, content
    out.tokens_in, out.tokens_out = _count(d, "prompt_eval_count"), _count(d, "eval_count")
    value = content.strip()
    if schema:
        try:
            value = json.loads(content)
        except ValueError:
            out.check = {"result": "fail", "rule": "json"}
            return out
    out.check, out.ok = _check(validate, value)
    out.value = value if out.ok else None
    return out


# the Haiku fallback

def _json_in(text):
    try:
        return json.loads(text.strip())
    except ValueError:
        pass
    i = text.find("{")
    if i < 0:
        return None
    try:
        return json.JSONDecoder().raw_decode(text, i)[0]
    except ValueError:
        return None


def _ask_haiku(prompt, schema, timeout, res, validate=None):
    res.haiku_called = True
    try:
        rc, out, err = common.sh(["claude", "-p", prompt, "--output-format", "json", "--model", "haiku", "--tools", ""],
                                 timeout=timeout, env=common.tier1_env())
        res.rc, res.err = rc, err
        res.usage = ledger.parse("cli:claude", out)
        res.text = ledger.text_of("cli:claude", out) if rc == 0 else ""
    except Exception as ex:
        res.rc, res.err = 1, f"{type(ex).__name__}: {ex}"
        return False
    if not res.text.strip():
        return False
    if schema:
        value = _json_in(res.text)
        if not isinstance(value, dict) or not _check(validate, value)[1]:
            return False
        res.value = value
    else:
        res.value = res.text
    return True


# the decision log

def decisions_path():
    return os.path.join(_state_root(), "local_llm", "decisions.jsonl")


def _rotate(path):
    with open(path) as f:
        lines = f.readlines()
    if len(lines) <= DECISIONS_MAX:
        return
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.writelines(lines[-DECISIONS_MAX:])
    os.replace(tmp, path)


def counter_path():
    return os.path.join(_state_root(), "local_llm", "counter.json")


def counter():
    """How many decisions have ever been logged. Unlike the row count it survives rotation, so the review triggers can use it."""
    try:
        with open(counter_path()) as f:
            n = json.load(f)["n"]
        return n if isinstance(n, int) and not isinstance(n, bool) and n >= 0 else 0
    except (OSError, ValueError, KeyError, TypeError):
        return 0


def _locked():
    """Hold the decision-log lock; the caller closes the returned fd. Refuses a state folder inside a git worktree."""
    base = _state_root()
    if common.in_git_worktree(base):
        raise PermissionError("decision log refuses to write inside a git worktree")
    d = os.path.join(base, "local_llm")
    os.makedirs(d, mode=0o700, exist_ok=True)
    os.chmod(d, 0o700)
    lock = os.open(os.path.join(d, ".lock"), os.O_CREAT | os.O_RDWR, 0o600)
    fcntl.flock(lock, fcntl.LOCK_EX)
    return lock


def _write_private(path, text):
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.replace(tmp, path)


def _next_seq(path):
    n = counter()
    if n == 0 and os.path.exists(path):  # a log from before the counter existed: continue from what is there
        try:
            with open(path) as f:
                n = sum(1 for _ in f)
        except OSError:
            n = 0
    return n + 1


def _append_decision(row):
    lock = _locked()
    try:
        path = decisions_path()
        row["seq"] = _next_seq(path)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a") as f:
            f.write(json.dumps(row, separators=(",", ":")) + "\n")
        os.chmod(path, 0o600)
        _write_private(counter_path(), json.dumps({"n": row["seq"]}))
        _rotate(path)
    finally:
        os.close(lock)


def read_decisions():
    """Every row still in the log, oldest first. Unreadable lines are skipped."""
    rows = []
    try:
        with open(decisions_path()) as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if isinstance(r, dict):
                    rows.append(r)
    except OSError:
        pass
    return rows


def update_decisions(fn):
    """Let fn(rows) change the logged rows in place (the review jobs fill `truth` this way); rewritten under the writers' lock."""
    lock = _locked()
    try:
        rows = read_decisions()
        changed = fn(rows)
        if changed:
            _write_private(decisions_path(), "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows))
        return changed
    finally:
        os.close(lock)


def _record(name, stored, prompt, local, route):
    try:
        _append_decision({"ts": common.iso(), "chore": name, "prompt_version": f"v{stored['version']}" if stored["version"] else "none",
                          "input": common.redact(prompt, INPUT_CAP), "output": common.redact(local.raw, OUTPUT_CAP),
                          "check": local.check, "route_used": route, "seconds": round(local.seconds, 3), "truth": None})
    except Exception as ex:
        common.log_error("local_llm.decision", ex)


# the health probe, for bin/checks

def _get_json(url, timeout):
    return _local_json(url, timeout)


def probe(s, limit_s=2.0, warm_timeout=30.0):
    """(pass | fail | skip, detail): the server answers, the model is pulled, and a 1-token call returns within limit_s.
    One untimed warm-up call comes first: a model that was unloaded needs seconds to load, and the route pays that once."""
    if not s.get("enabled"):
        return "skip", "[local_llm] is off or missing"
    try:
        tags = _get_json(s["url"] + "/api/tags", 5)
        names = {m.get("name") for m in tags.get("models", []) if isinstance(m, dict)}
    except Exception:
        return "fail", f"no answer from the server at {s['url']}"
    if s["model"] not in names and s["model"] + ":latest" not in names:
        return "fail", f"model {s['model']} is not pulled"
    body = {"model": s["model"], "messages": [{"role": "user", "content": "Reply with: ok"}], "stream": False, "think": False,
            "keep_alive": s["keep_alive"], "options": {"temperature": 0, "num_ctx": 8192, "num_predict": 1}}

    def call(timeout):
        t0 = time.monotonic()
        _local_json(s["url"].rstrip("/") + "/api/chat", timeout, body)
        return time.monotonic() - t0
    try:
        warm = call(warm_timeout)
        took = call(max(limit_s * 5, 5))
    except Exception:
        return "fail", f"{s['model']} did not answer a 1-token call"
    if took > limit_s:
        return "fail", f"{s['model']} answered in {took:.2f} s, over the {limit_s:g} s limit"
    return "pass", f"{s['model']} answers in {took:.2f} s (warm-up {warm:.1f} s)"


# the route

def run(name, prompt, *, schema=None, validate=None, template=None, haiku=True, cfg=None, project=None, task=None, haiku_timeout=90,
        haiku_prompt=None):
    """haiku_prompt: the text Haiku gets, verbatim. Default: the chore's stored system text, then `prompt` (the local model gets the
    system text as its own message, so a caller's `prompt` may be just the data). A structured answer (schema given) from Haiku is
    checked with `validate` too; free text from Haiku is the caller's to parse, as it always was."""
    t0 = time.monotonic()
    res = Result()
    s = settings(cfg)
    stored = load_prompt(name)
    schema = schema if schema is not None else stored["schema"]
    try:
        span = events.start("model.call", project, task, {"node": name, "openinference.span.kind": "LLM"})
    except Exception:
        span = None
    local = _Local()
    tried_local = bool(s["enabled"])
    try:
        if tried_local:
            local = _ask_local(s, prompt, schema, validate, stored)
            if local.ok:
                res.value, res.route, res.model = local.value, "local", s["model"]
        if haiku_prompt is None:
            haiku_prompt = (stored["system"] + "\n\n" + prompt) if stored["system"] else prompt
        if res.route != "local" and haiku and _ask_haiku(haiku_prompt, schema, haiku_timeout, res, validate):
            res.route, res.model = "haiku", "haiku"
        if res.route not in ("local", "haiku"):
            res.route, res.model = "template", ""
            res.value = template() if callable(template) else template
    except Exception as ex:
        common.log_error(f"local_llm.run {name}", ex)
        res.route, res.value = "template", None
    res.seconds = time.monotonic() - t0
    if local.reached:
        _record(name, stored, prompt, local, res.route)
    _close_span(span, res, local, s, tried_local)
    return res


def _close_span(span, res, local, s, tried_local):
    if span is None:
        return
    try:
        if res.route == "local":
            tin, tout, outcome, provider = local.tokens_in, local.tokens_out, "pass", "ollama"
        elif res.route == "haiku":
            tin, tout = sum(u.get("in", 0) for u in res.usage), sum(u.get("out", 0) for u in res.usage)
            outcome, provider = ("fallthrough" if tried_local else "pass"), "anthropic"
        else:
            tin = tout = 0
            outcome, provider = "error", None
        a = {"route": res.route, "outcome": outcome, "seconds": round(res.seconds, 3)}
        if res.model:
            a.update({"model": res.model, "llm.model_name": res.model, "llm.provider": provider})
            a.update({"tokens_in": tin, "tokens_out": tout, "llm.token_count.prompt": tin, "llm.token_count.completion": tout,
                      "llm.token_count.total": tin + tout})
        span.end(**a)
    except Exception as ex:
        common.log_error("local_llm.span", ex)


def chore(name, prompt, *, schema=None, validate=None, template=None, haiku=True, cfg=None, project=None, task=None, haiku_timeout=90,
          haiku_prompt=None):
    """(value, route). value is None when every route failed and there was no template."""
    r = run(name, prompt, schema=schema, validate=validate, template=template, haiku=haiku, cfg=cfg, project=project, task=task,
            haiku_timeout=haiku_timeout, haiku_prompt=haiku_prompt)
    return r.value, r.route
