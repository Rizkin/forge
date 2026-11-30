"""Task-note telemetry: frontmatter fields + three folded callouts, written by script (never by a model)."""
import glob, hashlib, json, os, re
from . import common, ledger, prices, transcript

BEGIN = "<!-- forge:telemetry (written by bin/telemetry; edits here are overwritten) -->"
END = "<!-- /forge:telemetry -->"
FIELDS = ("tokens_total", "cost_usd", "attempts", "fix_rounds", "fallthroughs", "spend_warning",
          "turn_limit_stops", "resumes", "review_rounds", "idle_min", "budget_used", "last_error_signature", "elapsed_min", "last_event")
QUOTED = ("budget_used", "last_error_signature", "last_event")  # written as quoted strings (commas, $, a hex signature that could read as a number)
IDLE_GAP_MIN = 20


def meta_path(project, task):
    return os.path.join(common.state_dir("usage", ledger.safe(project)), ledger.safe(task) + ".meta.json")


def lessons_path(project, task):
    return os.path.join(common.state_dir("usage", ledger.safe(project)), ledger.safe(task) + ".lessons.md")


def note_path(cfg, project, task):
    d = os.path.join(common.vault_forge(cfg), project)
    for folder in (glob.escape(d), glob.escape(os.path.join(d, "tasks"))):
        hits = sorted(glob.glob(os.path.join(folder, glob.escape(task) + "-*.md"))) + \
            sorted(glob.glob(os.path.join(folder, glob.escape(task) + ".md")))
        if hits:
            return hits[0]
    return None


def collect(cfg, project, task, with_transcript=True):
    lines = ledger.read(project, task)
    calls = [dict(l) for l in lines if l.get("kind", "call") == "call"]
    events = [l for l in lines if l.get("kind") == "event"]
    for c in calls:
        if c.get("cost_usd") is None:
            v = prices.cost(c.get("model"), c, cfg)
            c["cost_usd"] = None if v is None else round(v, 6)
    meta = common.read_json(meta_path(project, task), {})
    if with_transcript and meta.get("started"):
        try:
            for r in transcript.usage(meta.get("sessions", []), meta["started"], meta.get("ended")):
                v = prices.cost(r["model"], r, cfg)
                r["cost_usd"] = None if v is None else round(v, 6)
                calls.append(r)
        except Exception as ex:
            common.log_error("render.transcript", ex)
    return calls, events, meta


def budget_fields(cfg, calls, events, meta=None):
    """budget_used, last_error_signature, elapsed_min (active minutes) and last_event, from the ledger rows only (budget.py). Fail-open."""
    try:
        from . import budget
        rows = [c for c in calls if c.get("ts")]
        m = budget.measure(rows, events, meta or {})
        lim = budget.defaults(cfg)
        last = max((r for r in [*rows, *events] if r.get("ts")), key=lambda r: r["ts"], default=None)
        ev = f"{last['ts']} {last.get('role') or last.get('phase') or ''} {last.get('outcome', '')}".strip() if last else ""
        return {"budget_used": budget.used_text(m, lim), "last_error_signature": m["last_sig"], "elapsed_min": m["minutes"], "last_event": ev}
    except Exception as ex:
        common.log_error("render.budget_fields", ex)
        return {"budget_used": "", "last_error_signature": "", "elapsed_min": 0, "last_event": ""}


def summary(cfg, calls, events, meta=None):
    builder = [c for c in calls if str(c.get("role", "")).startswith("builder")]
    attempts = len({(c.get("phase"), c.get("attempt")) for c in builder})
    fix_rounds = len({c.get("attempt") for c in builder if c.get("phase") == "fix" and c.get("outcome") != "fallthrough"})
    fallthroughs = len({(c.get("phase"), c.get("attempt")) for c in calls if c.get("outcome") == "fallthrough"})
    tokens = sum(c.get("in", 0) + c.get("out", 0) + c.get("cache_read", 0) + c.get("cache_write", 0) for c in calls)
    cost = sum(c.get("cost_usd") or 0 for c in calls)
    warn = cost > float(cfg.get("telemetry", {}).get("spend_warn_usd", 0.50))
    once = lambda rows: {(c.get("ts"), c.get("phase"), c.get("attempt"), c.get("role"), c.get("outcome"), c.get("reason")) for c in rows}
    stops = once(c for c in builder if str(c.get("reason", "")).startswith("turn limit"))
    resumes = once(c for c in builder if c.get("outcome") == "resumed")
    review_rounds = {c.get("attempt") for c in calls if str(c.get("role", "")).startswith("reviewer:")}
    return {"tokens_total": tokens, "cost_usd": round(cost, 2) if cost >= 0.01 else round(cost, 4),
            "attempts": attempts, "fix_rounds": fix_rounds, "fallthroughs": fallthroughs, "spend_warning": warn,
            "turn_limit_stops": len(stops), "resumes": len(resumes), "review_rounds": len(review_rounds),
            "idle_min": idle_minutes(calls, events), **budget_fields(cfg, calls, events, meta)}


def idle_minutes(calls, events):
    """Estimated minutes nobody was working: for ledger rows more than IDLE_GAP_MIN apart, the sum of (gap - IDLE_GAP_MIN), rounded.
    An estimate: a row is written when its step ends, and the longest builder run seen was 14 minutes."""
    stamps = sorted(t for t in (common.parse_iso(r.get("ts")) for r in [*calls, *events] if r.get("ts")) if t)
    gaps = [(b - a).total_seconds() / 60 for a, b in zip(stamps, stamps[1:])]
    return round(sum(g - IDLE_GAP_MIN for g in gaps if g > IDLE_GAP_MIN))


def _n(v, exact):
    return ("" if exact else "~") + f"{int(v):,}"


def _usd(v):
    if v is None:
        return "⚑ unpriced"
    return f"{v:.2f}" if v >= 0.01 else f"{v:.4f}"


def callouts(cfg, calls, events, s, lessons):
    order = {p: i for i, p in enumerate(ledger.PHASES)}
    groups = {}
    for c in calls:
        k = (c.get("phase", "?"), c.get("model", "?"), c.get("route", "?"))
        g = groups.setdefault(k, {"in": 0, "out": 0, "cache_read": 0, "cache_write": 0, "exact": True, "cost": 0.0, "priced": True})
        for f in ("in", "out", "cache_read", "cache_write"):
            g[f] += int(c.get(f) or 0)
        g["exact"] &= bool(c.get("exact"))
        if c.get("cost_usd") is None:
            g["priced"] = False
        else:
            g["cost"] += c["cost_usd"]
    allx = all(g["exact"] for g in groups.values())
    t = {f: sum(g[f] for g in groups.values()) for f in ("in", "out", "cache_read", "cache_write")}
    out = [f"> [!abstract]- Usage: {'' if allx else '~'}{s['tokens_total']:,} tokens · ${_usd(s['cost_usd'])} API-equivalent"
           + (" · ⚠ over spend_warn_usd" if s["spend_warning"] else ""),
           "> | phase | model | route | in | out | cache r/w | exact | $ |", "> |---|---|---|---|---|---|---|---|"]
    for (ph, m, r), g in sorted(groups.items(), key=lambda kv: (order.get(kv[0][0], 99), kv[0][1])):
        e = g["exact"]
        out.append(f"> | {ph} | {m} | {r} | {_n(g['in'], e)} | {_n(g['out'], e)} | {_n(g['cache_read'], e)} / {_n(g['cache_write'], e)} | "
                   f"{'✓' if e else '~'} | {_usd(g['cost'] if g['priced'] else None)} |")
    out.append(f"> | **total** | | | **{_n(t['in'], allx)}** | **{_n(t['out'], allx)}** | **{_n(t['cache_read'], allx)} / {_n(t['cache_write'], allx)}** "
               f"| {'✓' if allx else '~'} | **{_usd(s['cost_usd'])}** |")
    unp = sorted({k[1] for k, g in groups.items() if not g["priced"]})
    if unp:
        out.append(f"> ⚑ unpriced: {', '.join(unp)} (add `[prices.override]` or `[prices.map]` in config.toml)")
    out.append("> `~` = estimated (chars/4) or read from the session transcript; $ = API-equivalent at `[prices]`.")
    out += ["", f"> [!warning]- Failures and iterations: {s['attempts']} attempts · {s['fix_rounds']} fix rounds · {s['fallthroughs']} fallthroughs"]
    items = [(c["ts"], f"{c['phase']} #{c.get('attempt', 1)} {c.get('role')} ({c.get('model')}): {c['outcome']}"
              + (f", {c['reason']}" if c.get("reason") else "")) for c in calls
             if c.get("ts") and (c.get("outcome") != "pass" or str(c.get("role", "")).startswith("builder"))]
    items += [(e["ts"], f"{e['phase']} {e.get('role')}: {e['outcome']}" + (f", {e['reason']}" if e.get("reason") else "")) for e in events]
    seen, lines = set(), []
    for _, text in sorted(items):
        if text not in seen:
            seen.add(text)
            lines.append(f"> - {text}")
    out += lines or ["> - none recorded"]
    out += ["", "> [!note]- Lessons"]
    out += [f"> {l}" for l in (lessons or "- (drafted at Task end)").strip().splitlines()]
    return "\n".join(out)


def set_frontmatter(text, values):
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not m:
        return text
    fm = m.group(1).splitlines()
    for k, v in values.items():
        val = "true" if v is True else "false" if v is False else str(v)
        for i, l in enumerate(fm):
            if re.match(rf"^{re.escape(k)}\s*:", l):
                end = i + 1
                while end < len(fm) and (fm[end].startswith((" ", "\t")) or not fm[end].strip()):
                    end += 1
                fm[i:end] = [f"{k}: {val}"]
                break
        else:
            fm.append(f"{k}: {val}")
    return "---\n" + "\n".join(fm) + "\n---\n" + text[m.end():]


def note_update(cfg, project, task, with_transcript=True):
    """The Task note as telemetry would write it: {"summary", "note" (path or None), "old", "new"}. Writes nothing."""
    calls, events, meta = collect(cfg, project, task, with_transcript)
    s = summary(cfg, calls, events, meta)
    lessons = open(lessons_path(project, task)).read() if os.path.exists(lessons_path(project, task)) else ""
    block = callouts(cfg, calls, events, s, lessons)
    note = note_path(cfg, project, task)
    if not note:
        return {"summary": s, "note": None, "old": None, "new": None, "old_sha": None}
    with open(note, "rb") as f:
        raw = f.read()
    old = raw.decode("utf-8", "replace").replace("\r\n", "\n")
    text = set_frontmatter(old, {k: (json.dumps(v) if k in QUOTED else v) for k, v in s.items()})
    full = f"{BEGIN}\n{block}\n{END}"
    if BEGIN in text and END in text:
        text = re.sub(re.escape(BEGIN) + r".*?" + re.escape(END), lambda _: full, text, count=1, flags=re.S)
    else:
        text = text.rstrip("\n") + "\n\n" + full + "\n"
    return {"summary": s, "note": note, "old": old, "new": text, "old_sha": hashlib.sha256(raw).hexdigest()}


def render(project, task, with_transcript=True):
    """Update the Task note. Returns the summary dict. Fail-open: errors are logged, never raised."""
    try:
        cfg = common.load_cfg()
        u = note_update(cfg, project, task, with_transcript)
        if not u["note"]:
            common.log_error("render", f"no Task note for {project}/{task}")
            return u["summary"]
        common.vault_write(cfg, os.path.relpath(u["note"], common.vault_forge(cfg)), u["new"])
        return u["summary"]
    except Exception as ex:
        common.log_error(f"render {project}/{task}", ex)
        return None


LESSONS_PROMPT = """You write the Lessons section of a software Task note. From the events and review findings below,
write 1 to 3 markdown bullets ("- ..."), each one short sentence, each a reusable lesson for future Tasks
(spec wording, tier choice, provider reliability, test gaps). No preamble, no headings, bullets only.
If nothing is worth learning, write exactly: - No new lessons.

EVENTS:
{events}

REVIEW FINDINGS (may be empty):
{reviews}
"""


def lessons_stale(cfg, project, task, run):
    """Why the background lessons job must not write, or None. Paths are built without creating directories."""
    base = os.path.join(os.path.expanduser(os.environ.get("FORGE_STATE_DIR", "~/.local/state/forge")), "usage", ledger.safe(project))
    meta = common.read_json(os.path.join(base, ledger.safe(task) + ".meta.json"), None)
    if not meta:
        return "Task telemetry removed"
    if not run or meta.get("lessons_run") != run:
        return "run superseded (a newer start/end)"
    if not os.path.exists(os.path.join(base, ledger.safe(task) + ".jsonl")):
        return "ledger removed"
    if not note_path(cfg, project, task):
        return "Task note removed"
    return None


def draft_lessons(project, task, reviews_dir=None, timeout=90, run=None):
    """The local model first (forgelib/local_llm.py), then Haiku via `claude -p` (Tier 1 route). Haiku tokens are logged. Fail-open.
    Writes nothing unless the Task still exists and `run` is still its current run: checked before the Haiku call
    and again just before writing (the call takes long enough for a cleanup or a new run to happen)."""
    try:
        cfg = common.load_cfg()
        why = lessons_stale(cfg, project, task, run)
        if why:
            common.log_error(f"lessons {project}/{task}", f"skipped: {why}")
            return []
        calls, events, _ = collect(cfg, project, task, with_transcript=False)
        ev = [f"{c.get('phase')} {c.get('role')} {c.get('model')} -> {c.get('outcome')} {c.get('reason', '')}" for c in calls]
        ev += [f"{e.get('phase')} {e.get('role')} -> {e.get('outcome')} {e.get('reason', '')}" for e in events]
        rv = ""
        if reviews_dir and os.path.isdir(reviews_dir):
            for p in sorted(glob.glob(os.path.join(reviews_dir, "*.md"))):
                rv += f"\n## {os.path.basename(p)}\n" + open(p, errors="replace").read()[:3000]
        if any(r.search(rv) for r in common.SECRET_RE):
            rv = "(withheld: secret scan matched)"
        prompt = LESSONS_PROMPT.format(events="\n".join(ev)[:6000] or "(none)", reviews=rv[:9000] or "(none)")
        model = cfg.get("roles", {}).get("status_and_notes", "haiku")
        if model == "local":
            model = "haiku-5-5"
        from . import local_llm
        res = local_llm.run("lessons_draft", prompt, validate=local_llm.CHECKS["lessons_draft"], cfg=cfg, project=project, task=task,
                            haiku_timeout=timeout, haiku_prompt=prompt)
        text = res.value if isinstance(res.value, str) else ""
        why = lessons_stale(cfg, project, task, run)
        if why:
            toks = sum((u.get("in") or 0) + (u.get("out") or 0) for u in res.usage)
            common.log_error(f"lessons {project}/{task}", f"discarded after the call ({toks} tokens unlogged): {why}")
            return []
        if res.haiku_called:
            ledger.log("lessons", "lessons:haiku", "cli:claude", model=model, usage=res.usage, prompt=prompt, output=res.text,
                       outcome="pass" if res.rc == 0 and res.text else "error", reason="" if res.rc == 0 else res.err,
                       project=project, task=task)
        bullets = [l.strip() for l in text.splitlines() if l.strip().startswith(("-", "*"))][:3]
        if bullets:
            common.write_atomic(lessons_path(project, task), "\n".join("- " + common.redact(b.lstrip("-* "), 300) for b in bullets) + "\n")
        render(project, task)
        return bullets
    except Exception as ex:
        common.log_error(f"lessons {project}/{task}", ex)
        return []
