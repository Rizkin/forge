"""Main-session and subagent tokens from Claude Code transcripts, for a Task's time window (marked ~)."""
import glob, json, os, re
from . import common, prices

ROOT = os.path.expanduser(os.environ.get("FORGE_TRANSCRIPTS", "~/.claude/projects"))


def files(session_id):
    main = glob.glob(os.path.join(ROOT, "*", f"{session_id}.jsonl"))
    subs = glob.glob(os.path.join(ROOT, "*", session_id, "subagents", "*.jsonl"))
    return main, subs


def _phase(meta):
    d = f"{meta.get('description', '')} {meta.get('agentType', '')}".lower()
    if "verif" in d:
        return "verify"
    if "review" in d:
        return "review"
    return "orchestrator"


def _scan(path, since, until, cutoff_mtime):
    if os.path.getmtime(path) < cutoff_mtime:
        return {}
    msgs = {}
    with open(path, errors="replace") as f:
        for line in f:
            if '"assistant"' not in line or '"usage"' not in line:
                continue
            try:
                o = json.loads(line)
            except Exception:
                continue
            if o.get("type") != "assistant":
                continue
            ts = common.parse_iso(o.get("timestamp"))
            if not ts or ts < since or (until and ts > until):
                continue
            m = o.get("message") or {}
            u = m.get("usage") or {}
            if not u or m.get("model") in (None, "<synthetic>"):
                continue
            msgs[m.get("id") or o.get("uuid")] = (m.get("model"), u)
    return msgs


def usage(sessions, since, until=None):
    """Rows {phase, role, model, route, in, out, cache_read, cache_write, exact:False}."""
    since_t = common.parse_iso(since)
    until_t = common.parse_iso(until) if until else None
    if not since_t:
        return []
    cutoff = since_t.timestamp() - 60
    agg = {}
    for sid in sessions or []:
        main, subs = files(sid)
        sources = [(p, "orchestrator", "main-session") for p in main]
        for p in subs:
            meta = common.read_json(p[:-len(".jsonl")] + ".meta.json", {})
            sources.append((p, _phase(meta), "subagent:" + re.sub(r"\W+", "-", meta.get("agentType", "agent"))))
        for p, phase, role in sources:
            for model, u in _scan(p, since_t, until_t, cutoff).values():
                k = (phase, role, prices.canonical(model))
                a = agg.setdefault(k, [0, 0, 0, 0])
                a[0] += int(u.get("input_tokens") or 0)
                a[1] += int(u.get("output_tokens") or 0)
                a[2] += int(u.get("cache_read_input_tokens") or 0)
                a[3] += int(u.get("cache_creation_input_tokens") or 0)
    return [{"phase": ph, "role": role, "model": m, "route": "session" if role == "main-session" else "subagent",
             "in": a[0], "out": a[1], "cache_read": a[2], "cache_write": a[3], "exact": False}
            for (ph, role, m), a in sorted(agg.items())]
