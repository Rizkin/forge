"""Read-only views for the UI: the event spool, runner state and the usage ledger. Standard library only; never writes, never creates a folder.

Everything returned passes a filter: spool attributes only if their key is on the events.ATTRS allow-list and the value is a number,
a boolean or a short string; runner state only the fields named in STATE_FIELDS (never the brief, the worktree path, the check command
or the verifier's notes); ledger rows only the numeric and name fields (never the `reason` text).
"""
import json, os
from . import common, events, ledger, obs

_SPOOL = {}   # path -> (mtime_ns, size, parsed)
_LEDGER = {}  # path -> (mtime_ns, size, rows)

STATE_FIELDS = ("task", "project", "tier", "stage", "attempt", "fix_round", "reviews", "max_fix", "builder_family", "build_outcome",
                "check_ok", "review_gate", "verify_verdict", "leftovers", "orch_digest")
ROW_FIELDS = ("ts", "task", "phase", "role", "model", "route", "in", "out", "cache_read", "cache_write", "cost_usd", "attempt", "outcome")


def _root():
    return events._state_root()


def clean_attrs(attrs):
    out = {}
    for k, v in (attrs or {}).items():
        if k in events.ATTRS and (isinstance(v, (bool, int, float)) or (isinstance(v, str) and len(v) <= 80)):
            out[k] = v
    return out


def parse_spool(path):
    """{"spans": {id: span}, "points": [...], "last_ts": float} for one spool file (cached by mtime and size)."""
    try:
        st = os.stat(path)
    except OSError:
        return {"spans": {}, "points": [], "last_ts": 0.0}
    hit = _SPOOL.get(path)
    if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
        return hit[2]
    recs, _ = obs._read_from(path, 0)
    spans, points, last = {}, [], 0.0
    for r in recs:
        sid, typ, ts = r["span_id"], r.get("type"), float(r.get("ts") or 0)
        last = max(last, ts)
        if typ == "start":
            spans[sid] = {"id": sid, "parent": r.get("parent_id"), "name": r.get("name"), "project": r.get("project"), "task": r.get("task"),
                          "trace_id": r.get("trace_id"), "start": ts, "end": None, "hb": ts, "attrs": clean_attrs(r.get("attrs")), "pid": r.get("pid")}
        elif typ == "heartbeat" and sid in spans:
            spans[sid]["hb"] = max(spans[sid]["hb"], ts)
        elif typ == "end" and sid in spans:
            spans[sid]["end"] = ts
            spans[sid]["attrs"].update(clean_attrs(r.get("attrs")))
        elif typ == "point":
            points.append({"id": sid, "parent": r.get("parent_id"), "name": r.get("name"), "task": r.get("task"), "trace_id": r.get("trace_id"),
                           "ts": ts, "attrs": clean_attrs(r.get("attrs"))})
    parsed = {"spans": spans, "points": points, "last_ts": last}
    _SPOOL[path] = (st.st_mtime_ns, st.st_size, parsed)
    return parsed


def spool_tasks(project):
    """{task: parsed spool} for one project. A project with no spool folder gives {}."""
    d = os.path.join(_root(), "events", ledger.safe(project))
    out = {}
    try:
        names = sorted(n for n in os.listdir(d) if n.endswith(".jsonl"))
    except OSError:
        return out
    for n in names:
        out[n[:-6]] = parse_spool(os.path.join(d, n))
    return out


def is_stale(span, now):
    return span["end"] is None and bool(span["attrs"].get("forge.hb")) and now - span["hb"] > events.STALE_S


def owner_dead(span):
    return span["end"] is None and bool(span.get("pid")) and not obs._alive(span["pid"])


def runner_states(project):
    """{task: filtered runner state} from $FORGE_STATE_DIR/runner/<project>/<task>/state.json."""
    base = os.path.join(_root(), "runner", ledger.safe(project))
    out = {}
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return out
    for n in names:
        p = os.path.join(base, n, "state.json")
        try:
            with open(p) as f:
                raw = json.load(f)
            mtime = os.path.getmtime(p)
        except (OSError, ValueError):
            continue
        if not isinstance(raw, dict):
            continue
        st = {k: raw.get(k) for k in STATE_FIELDS if k in raw}
        st["ready"] = bool(raw.get("ready_sha"))
        st["stop_reason"] = common.redact(raw.get("stop_reason"), 160) if raw.get("stop_reason") else None
        hist = raw.get("history") if isinstance(raw.get("history"), list) else []
        st["history"] = [[str(h[0])[:20], str(h[1])[:20], h[2] if isinstance(h[2], (int, float)) else 0]
                         for h in hist if isinstance(h, (list, tuple)) and len(h) >= 3]
        st["mtime"] = mtime
        out[str(raw.get("task") or n)] = st
    return out


def ledger_rows(project):
    """Model-call rows of every Task in the project, reduced to the numeric and name fields."""
    base = os.path.join(_root(), "usage", ledger.safe(project))
    out = []
    try:
        names = sorted(n for n in os.listdir(base) if n.endswith(".jsonl"))
    except OSError:
        return out
    for n in names:
        p = os.path.join(base, n)
        try:
            st = os.stat(p)
        except OSError:
            continue
        hit = _LEDGER.get(p)
        if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
            out.extend(hit[2])
            continue
        rows = []
        try:
            with open(p) as f:
                for line in f:
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(r, dict) and r.get("kind", "call") == "call":
                        rows.append({k: r.get(k) for k in ROW_FIELDS})
        except OSError:
            continue
        _LEDGER[p] = (st.st_mtime_ns, st.st_size, rows)
        out.extend(rows)
    return out
