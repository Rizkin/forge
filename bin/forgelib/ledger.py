"""Usage ledger: one JSON line per model call, outside every repo and the vault. Fail-open throughout."""
import json, math, os, re
from . import common, prices

PHASES = ("orchestrator", "build", "review", "verify", "fix", "lessons", "checks")
OUTCOMES = ("pass", "fail", "error", "fallthrough", "resumed")


def context(project=None, task=None, phase=None):
    cur = common.read_json(os.path.join(common.state_dir(), "current.json"), {})
    project = project or os.environ.get("FORGE_PROJECT") or cur.get("project") or "_adhoc"
    task = task or os.environ.get("FORGE_TASK") or cur.get("task") or f"adhoc-{common.iso()[:10]}"
    phase = phase or os.environ.get("FORGE_PHASE") or cur.get("phase") or "build"
    return project, task, phase


def safe(name):
    return re.sub(r"[^A-Za-z0-9._-]", "_", str(name))[:80] or "_"


def path(project, task):
    return os.path.join(common.state_dir("usage", safe(project)), safe(task) + ".jsonl")


def read(project, task):
    out = []
    try:
        with open(path(project, task)) as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except Exception:
                    continue
    except FileNotFoundError:
        pass
    return out


def estimate(prompt="", output=""):
    return {"in": math.ceil(len(prompt or "") / 4), "out": math.ceil(len(output or "") / 4),
            "cache_read": 0, "cache_write": 0, "exact": False}


def _u(i=0, o=0, cr=0, cw=0, **kw):
    d = {"in": max(0, int(i or 0)), "out": max(0, int(o or 0)), "cache_read": int(cr or 0), "cache_write": int(cw or 0), "exact": True}
    d.update({k: v for k, v in kw.items() if v is not None})
    return d


def parse(route, text):
    """Normalized usage list from a tool's JSON output, or [] when the route does not report usage."""
    objs = list(common.json_lines(text))
    if not objs and text and text.strip().startswith("{"):
        try:
            objs = [json.loads(text)]
        except Exception:
            objs = []
    if route.startswith("cli:claude"):
        res = [o for o in objs if o.get("type") == "result"]
        if not res:
            return []
        r = res[-1]
        mu = r.get("modelUsage") or {}
        if mu:
            return [_u(v.get("inputTokens"), v.get("outputTokens"), v.get("cacheReadInputTokens"),
                       v.get("cacheCreationInputTokens"), model=m, cost_reported=v.get("costUSD")) for m, v in mu.items()]
        u = r.get("usage") or {}
        return [_u(u.get("input_tokens"), u.get("output_tokens"), u.get("cache_read_input_tokens"),
                   u.get("cache_creation_input_tokens"), cost_reported=r.get("total_cost_usd"))]
    if route == "cli:codex":
        us = [o["usage"] for o in objs if o.get("type") == "turn.completed" and o.get("usage")]
        if not us:
            return []
        s = lambda k: sum(int(u.get(k) or 0) for u in us)
        return [_u(s("input_tokens") - s("cached_input_tokens"), s("output_tokens"), s("cached_input_tokens"), s("cache_write_input_tokens"))]
    if route == "cli:opencode":
        parts = [o.get("part", {}) for o in objs if o.get("type") == "step_finish"]
        if not parts:
            return []
        t = [p.get("tokens", {}) for p in parts]
        s = lambda f: sum(int(f(x) or 0) for x in t)
        return [_u(s(lambda x: x.get("input")), s(lambda x: x.get("output")) + s(lambda x: x.get("reasoning")),
                   s(lambda x: (x.get("cache") or {}).get("read")), s(lambda x: (x.get("cache") or {}).get("write")),
                   cost_reported=round(sum(float(p.get("cost") or 0) for p in parts), 6))]
    if route == "cli:cmd":
        res = [o for o in objs if o.get("type") == "result" and o.get("usage")]
        if not res:
            return []
        u = res[-1]["usage"]
        return [_u(u.get("inputTokens"), u.get("outputTokens"), u.get("cacheReadTokens"), u.get("cacheWriteTokens"))]
    if route.startswith("http:anthropic"):
        u = (objs[-1] if objs else {}).get("usage") or {}
        return [_u(u.get("input_tokens"), u.get("output_tokens"), u.get("cache_read_input_tokens"), u.get("cache_creation_input_tokens"))] if u else []
    if route == "http:openrouter":
        u = (objs[-1] if objs else {}).get("usage") or {}
        if not u:
            return []
        cached = int((u.get("prompt_tokens_details") or {}).get("cached_tokens") or u.get("cached_tokens") or 0)
        return [_u(int(u.get("prompt_tokens") or 0) - cached, u.get("completion_tokens"), cached, 0, cost_reported=u.get("cost"))]
    return []


def text_of(route, text):
    """The model's reply text from a tool's JSON output (falls back to the raw text)."""
    objs = list(common.json_lines(text))
    try:
        if route.startswith("cli:claude"):
            r = [o for o in objs if o.get("type") == "result"]
            return r[-1].get("result", "") if r else text
        if route == "cli:codex":
            items = [o["item"].get("text", "") for o in objs if o.get("type") == "item.completed" and o.get("item", {}).get("type") == "agent_message"]
            return "\n".join(items) if items else text
        if route == "cli:opencode":
            return "".join(o["part"].get("text", "") for o in objs if o.get("type") == "text") or text
        if route == "cli:cmd":
            r = [o for o in objs if o.get("type") == "result"]
            return r[-1].get("finalText", "") if r else text
    except Exception:
        pass
    return text


def _append(project, task, rec):
    p = path(project, task)
    root = os.path.dirname(p)
    if common.in_git_worktree(root):
        raise PermissionError("ledger refuses to write inside a git worktree")
    try:
        if common.inside(root, common.vault_forge(common.load_cfg())):
            raise PermissionError("ledger refuses to write inside the vault")
    except (FileNotFoundError, KeyError):
        pass
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a") as f:
        f.write(json.dumps(rec, separators=(",", ":")) + "\n")


def next_attempt(phase, group, project=None, task=None):
    """1 + the number of distinct attempts already logged for this phase and role group."""
    try:
        project, task, phase = context(project, task, phase)
        prior = {l.get("attempt") for l in read(project, task)
                 if l.get("kind", "call") == "call" and l.get("phase") == phase and (l.get("group") or l.get("role")) == group}
        return len(prior) + 1
    except Exception as ex:
        common.log_error("ledger.next_attempt", ex)
        return 1


def log(phase, role, route, model=None, usage=None, prompt="", output="", outcome="pass", reason="",
        project=None, task=None, attempt=None, att_type=None, sig=None, err=None, changed=None):
    """Record one model call. Never raises; never blocks for long. The optional att_type (build|retry|tier_esc|infra), sig (error
    signature, 16 hex), err (the failure in words) and changed (what the attempt touched) are the failure budget's inputs (budget.py)."""
    try:
        project, task, ph = context(project, task, phase)
        cfg = common.load_cfg()
        rows = usage if isinstance(usage, list) else ([usage] if usage else [])
        rows = [r for r in rows if r]
        if not rows:
            rows = [estimate(prompt, output)]
        group = "builder" if role.startswith("builder") else role
        if attempt is None:
            attempt = next_attempt(ph, group, project, task)
        ts = common.iso()
        for r in rows:
            m = prices.canonical(r.get("model") or model, cfg)
            c = prices.cost(m, r, cfg)
            rec = {"ts": ts, "kind": "call", "project": project, "task": task, "phase": ph, "role": role, "group": group,
                   "model": m, "route": route, "in": r["in"], "out": r["out"], "cache_read": r.get("cache_read", 0),
                   "cache_write": r.get("cache_write", 0), "exact": bool(r.get("exact")),
                   "cost_usd": None if c is None else round(c, 6), "cost_reported_usd": r.get("cost_reported"),
                   "attempt": attempt, "outcome": outcome if outcome in OUTCOMES else "error",
                   "reason": common.redact(reason, 120)}
            if att_type in ("build", "retry", "tier_esc", "infra"):
                rec["att_type"] = att_type
            if sig and re.fullmatch(r"[0-9a-f]{1,16}", str(sig)):
                rec["sig"] = str(sig)
            if err:
                rec["err"] = common.redact(err, 120)
            if changed:
                rec["changed"] = common.redact(changed, 120)
            _append(project, task, rec)
    except Exception as ex:
        common.log_error(f"ledger.log {role}", ex)


def event(phase, role, outcome, reason="", project=None, task=None):
    """A non-model record (verifier verdict, review triage) for the Failures callout."""
    try:
        project, task, ph = context(project, task, phase)
        _append(project, task, {"ts": common.iso(), "kind": "event", "project": project, "task": task, "phase": ph,
                                "role": role, "outcome": outcome if outcome in OUTCOMES else "error",
                                "reason": common.redact(reason, 160)})
    except Exception as ex:
        common.log_error(f"ledger.event {role}", ex)
