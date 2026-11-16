"""Backfill: turn history Forge already has (the usage ledger) into the places the new views read. Standard library only.

    obs_backfill(project)       ledger rows -> finished `model.call` spans in the event spool, marked forge.backfill=1
    telemetry_backfill(...)     re-render every Task note's telemetry panel that has ledger rows, and write Forge/<project>/History.md

Both are idempotent (run twice, same result) and the vault is only written through vault_write_guarded: a note that changed since it was
read is skipped and reported, never overwritten. Nothing here reads or writes a prompt, a completion or a ledger `reason` text into a span
or a note: spans carry the row's tokens, route, model, outcome, stage and attempt; History.md carries counts, tokens and minutes.
"""
import fcntl, hashlib, json, os
from . import common, events, ledger, obs, render, uispool, vault

NUM_FIELDS = (("in", "tokens_in"), ("out", "tokens_out"), ("cache_read", "cache_read"), ("cache_write", "cache_write"))


def ledger_dir(project):
    return os.path.join(events._state_root(), "usage", ledger.safe(project))


def ledger_files(project):
    """[(task, path)] for each <task>.jsonl in the project's ledger folder (never creates the folder)."""
    d = ledger_dir(project)
    try:
        return [(n[:-6], os.path.join(d, n)) for n in sorted(os.listdir(d)) if n.endswith(".jsonl")]
    except OSError:
        return []


def read_rows(path):
    rows = []
    try:
        with open(path) as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if isinstance(r, dict) and r.get("kind", "call") == "call":
                    rows.append(r)
    except OSError:
        pass
    return rows


def span_id_for(row):
    """A stable id from the row's own content, so the same row always becomes the same span."""
    return hashlib.sha256(("backfill:" + json.dumps(row, sort_keys=True, separators=(",", ":"))).encode()).hexdigest()[:16]


def _ts(row):
    try:
        return round(common.parse_iso(row["ts"]).timestamp(), 3)
    except Exception:
        return None


def _attrs(row):
    a = {"forge.backfill": 1, "route": row.get("route"), "model": row.get("model"), "stage": row.get("phase"), "attempt": row.get("attempt"),
         "outcome": row.get("outcome"), "openinference.span.kind": "LLM", "llm.model_name": row.get("model")}
    nums = {k: int(row.get(src) or 0) for src, k in NUM_FIELDS}
    a.update(nums)
    a["llm.token_count.prompt"] = nums["tokens_in"] + nums["cache_read"] + nums["cache_write"]
    a["llm.token_count.completion"] = nums["tokens_out"]
    a["llm.token_count.total"] = a["llm.token_count.prompt"] + nums["tokens_out"]
    return {k: v for k, v in a.items() if v is not None}


def obs_backfill(project, dry=False):
    path = os.path.join(common.state_dir("backfill"), ledger.safe(project) + ".lock")
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        return _obs_backfill(project, dry)
    finally:
        os.close(fd)


def _obs_backfill(project, dry=False):
    """{"rows", "new", "present", "skipped", "tasks"}. Appends start and end records to each Task's spool file unless `dry`."""
    out = {"rows": 0, "new": 0, "present": 0, "skipped": 0, "tasks": 0}
    for task, path in ledger_files(project):
        rows = read_rows(path)
        if not rows:
            continue
        out["tasks"] += 1
        records = obs._read_from(events.spool_path(project, task), 0)[0]
        starts = {r["span_id"] for r in records if r.get("type") == "start"}
        ends = {r["span_id"] for r in records if r.get("type") == "end"}
        trace = events.trace_id_for(project, task)
        for row in rows:
            out["rows"] += 1
            ts, sid = _ts(row), span_id_for(row)
            if ts is None:
                out["skipped"] += 1
            elif sid in starts and sid in ends:
                out["present"] += 1
            else:
                out["new"] += 1
                if not dry:
                    attrs, _ = events.sanitize(_attrs(row))
                    base = {"v": events.V, "trace_id": trace, "span_id": sid, "parent_id": None, "name": "model.call", "project": project, "task": task}
                    if sid not in starts:
                        events._write(project, task, {**base, "type": "start", "ts": ts, "attrs": attrs})
                    if sid not in ends:
                        events._write(project, task, {**base, "type": "end", "ts": ts, "attrs": {"outcome": attrs.get("outcome", "pass")}})
                starts.add(sid)
                ends.add(sid)
    return out


# ---------------------------------------------------------------- telemetry backfill

def _round(v):
    return round(v, 2) if v >= 0.01 else round(v, 4)


def task_stats(cfg, project, task):
    calls, evs, _ = render.collect(cfg, project, task, with_transcript=False)
    s = render.summary(cfg, calls, evs)
    builds = {c.get("attempt") for c in calls if str(c.get("role", "")).startswith("builder") and c.get("phase") == "build"}
    stalls = sum(1 for c in calls if c.get("outcome") != "pass" and events.error_class(c.get("reason")) in ("rate_limit", "balance"))
    return {"task": task, "tokens": s["tokens_total"], "cost": s["cost_usd"], "attempts": s["attempts"], "reruns": max(len(builds) - 1, 0),
            "resumes": s["resumes"], "fix_rounds": s["fix_rounds"], "fallthroughs": s["fallthroughs"], "stalls": stalls, "calls": calls}


def history_md(cfg, project):
    tiers = {}
    for n in vault.list_notes(cfg, project):
        if n["fm"].get("type") == "task":
            tid = n["title"].split(":", 1)[0].strip()
            tiers[tid] = n["fm"].get("tier")
    stats = [task_stats(cfg, project, t) for t, p in ledger_files(project) if read_rows(p)]
    spool = uispool.spool_tasks(project)
    mins = {}
    for sp in spool.values():
        for s in sp["spans"].values():
            if s["name"] == "model.call" and s["end"] and not s["attrs"].get("forge.backfill") and s["attrs"].get("route"):
                m = mins.setdefault(s["attrs"]["route"], 0.0)
                mins[s["attrs"]["route"]] = m + (s["end"] - s["start"]) / 60
    routes = {}
    for st in stats:
        for c in st["calls"]:
            r = routes.setdefault(c.get("route") or "?", {"calls": 0, "tokens": 0, "pass": 0})
            r["calls"] += 1
            r["tokens"] += sum(int(c.get(k) or 0) for k in ("in", "out", "cache_read", "cache_write"))
            r["pass"] += 1 if c.get("outcome") == "pass" else 0
    lines = ["---", "type: history", f"project: {project}", "---", f"# History: {project}", "",
             "Written by `bin/telemetry backfill` from the usage ledger and the event spool. Counts, tokens and minutes only: no prompts, no outputs. "
             "Re-run the command to refresh it; edits here are overwritten.", "", "## Per Task", "",
             "| Task | Tier | Tokens | $ (API-equivalent) | Builder runs | Build reruns | Resumes | Fix rounds | Quota stalls |", "|---|---|---|---|---|---|---|---|---|"]
    for st in sorted(stats, key=lambda s: s["task"]):
        lines.append(f"| {st['task']} | {tiers.get(st['task'], '') if tiers.get(st['task']) is not None else ''} | {st['tokens']:,} | {_round(st['cost'])} | {st['attempts']} | "
                     f"{st['reruns']} | {st['resumes']} | {st['fix_rounds']} | {st['stalls']} |")
    lines += ["", "## Per route", "", "| Route | Calls | Minutes (timed spans only) | Tokens | Pass rate |", "|---|---|---|---|---|"]
    for name, r in sorted(routes.items()):
        lines.append(f"| {name} | {r['calls']} | {round(mins[name], 1) if name in mins else 'n/a'} | {r['tokens']:,} | {round(100 * r['pass'] / r['calls'])}% |")
    return "\n".join(lines) + "\n", stats


def _guarded(cfg, rel, new, old, sha, dry, report):
    """Write `new` to the vault note `rel` through the hash guard. `old` and `sha` describe the note as it was READ, before `new` was
    built, so an edit made in between is caught. Appends (rel, outcome) to report."""
    if old == new:
        report.append((rel, "unchanged"))
    elif dry:
        report.append((rel, "would write" if sha else "would create"))
    else:
        try:
            vault.vault_write_guarded(cfg, rel, new, sha)
            report.append((rel, "written" if sha else "created"))
        except vault.GuardConflict as ex:
            report.append((rel, f"SKIPPED, changed since it was read ({str(ex)[:60]})"))


def telemetry_backfill(cfg, project, dry=False, with_transcript=True):
    """[(relative note path, outcome)]: the Task panels with ledger rows, then History.md."""
    report, root = [], common.vault_forge(cfg)
    for task, path in ledger_files(project):
        if not read_rows(path):
            continue
        u = render.note_update(cfg, project, task, with_transcript)
        if not u["note"]:
            report.append((f"{project}/{task}", "no Task note"))
            continue
        _guarded(cfg, os.path.relpath(u["note"], root), u["new"], u["old"], u["old_sha"], dry, report)
    rel = f"{project}/History.md"
    hpath = os.path.join(root, rel)
    hsha = vault.sha256_file(hpath)
    hold = open(hpath, encoding="utf-8", errors="replace").read().replace("\r\n", "\n") if hsha else None
    text, _ = history_md(cfg, project)
    _guarded(cfg, rel, text, hold, hsha, dry, report)
    return report
