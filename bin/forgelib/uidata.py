"""The JSON behind `bin/ui`: board, live view, Task detail, orchestration, roles, history, activity. Standard library only.

Every function takes a `Ctx` and a project name and returns a plain dict. Vault notes contribute frontmatter and titles only; the spool,
runner state and ledger go through the filters in uispool.py. Reading never writes anything; the UI's writes are in uiwrite.py, and the
only thing here that writes is `activity_append`.
"""
import json, os, re, time, urllib.request
from . import common, events, ledger, orchestration as orch, orchsave, prompts, rolesedit, skills as skillslib, stack, uiroles, uispool, vault

LISTING_TTL_S = 15
IDLE_ALERT_S = 1800
TASK_ID = re.compile(r"^([A-Za-z]+-\d+[A-Za-z]?)\b")
STAGES = {"preflight": "Preflight", "build": "Build", "check": "Check", "review": "Review", "fix": "Fix", "verify": "Verify"}
TELEMETRY = ("tokens_total", "cost_usd", "attempts", "fix_rounds", "fallthroughs", "turn_limit_stops", "resumes", "review_rounds", "idle_min", "spend_warning",
             "budget_used", "last_error_signature", "elapsed_min", "last_event")
ENDED_STATES = ("Ready", "Stopped", "Paused", "AwaitingGate")  # any other stage, a node id or a legacy stage name, is a run in progress
STATUSES = ("todo", "doing", "blocked", "done")


class NotFound(Exception):
    pass


class Ctx:
    """Config, the clock, and a Phoenix project-id lookup (done lazily and at most once per 20 s when Phoenix is down)."""

    def __init__(self, cfg=None, now=None, fetch=None):
        self.cfg = cfg if cfg is not None else common.load_cfg()
        self._now = now
        self._fetch = fetch or self._http_projects
        self._pids, self._pids_at = None, 0.0
        self.port = stack.settings(self.cfg)["phoenix_port"]

    def now(self):
        return self._now() if callable(self._now) else (self._now if self._now is not None else time.time())

    def _http_projects(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/v1/projects", timeout=1.5) as r:
            return {p["name"]: p["id"] for p in json.load(r).get("data", [])}

    def phoenix_url(self, project, trace_id):
        base = f"http://127.0.0.1:{self.port}"
        if not trace_id:
            return None
        if self._pids is None or (project not in self._pids and time.monotonic() - self._pids_at > 20):
            try:
                self._pids = self._fetch()
            except Exception:
                self._pids = {} if self._pids is None else self._pids
            self._pids_at = time.monotonic()
        pid = (self._pids or {}).get(project)
        return f"{base}/projects/{pid}/spans/{trace_id}" if pid else None


def need_project(ctx, project):
    if not vault._safe_name(project) or project not in vault.projects(ctx.cfg):
        raise NotFound(f"no such project: {project!r}")
    return project


def _notes(ctx, project):
    return vault.list_notes(ctx.cfg, project, max_age=LISTING_TTL_S)


# ---------------------------------------------------------------- board

def _task_id(n):
    m = TASK_ID.match(n["title"] or "") or TASK_ID.match(os.path.basename(n["rel"]))
    return m.group(1) if m else None


def _task_row(n):
    fm = n["fm"]
    tid = _task_id(n)
    title = n["title"]
    if tid and title.startswith(tid):
        title = title[len(tid):].lstrip(": ").strip() or title
    row = {"id": tid, "title": title, "rel": n["rel"], "status": fm.get("status") or "todo", "tier": fm.get("tier"), "stage": fm.get("stage"),
           "story": vault.link_target(fm.get("story")), "epic": vault.link_target(fm.get("epic")), "wave": fm.get("wave"),
           "work_class": fm.get("work_class") or "production", "pr": fm.get("pr") or "", "updated": fm.get("updated"),
           "blocked_by": [str(x) for x in fm.get("blocked_by", [])] if isinstance(fm.get("blocked_by"), list) else [],
           "roles": fm.get("roles") if isinstance(fm.get("roles"), list) else [], "skills": fm.get("skills") if isinstance(fm.get("skills"), list) else [],
           "verify_skills": fm.get("verify_skills") if isinstance(fm.get("verify_skills"), list) else [],
           "needs_user": bool(fm.get("needs_user")), "blocked_reason": common.redact(fm.get("blocked_reason"), 160) if fm.get("blocked_reason") else ""}
    row["telemetry"] = {k: fm[k] for k in TELEMETRY if k in fm}
    return row


def _counts(rows):
    c = {s: 0 for s in STATUSES}
    for r in rows:
        c[r["status"]] = c.get(r["status"], 0) + 1
    c["total"] = len(rows)
    c["pct"] = round(100 * c["done"] / c["total"]) if c["total"] else 0
    return c


def _graph(tasks):
    """(edges, depth, critical path over all Tasks, critical path over unfinished Tasks, cycle members, missing blockers)."""
    ids = {t["id"] for t in tasks}
    blockers = {t["id"]: [b for b in t["blocked_by"] if b in ids] for t in tasks}
    missing = {t["id"]: [b for b in t["blocked_by"] if b not in ids] for t in tasks if any(b not in ids for b in t["blocked_by"])}
    edges = [{"from": b, "to": t} for t, bs in blockers.items() for b in bs]
    cycles = set()

    def longest(skip):
        memo, best_pred = {}, {}

        def go(t, stack_):
            if t in memo:
                return memo[t]
            if t in stack_:
                cycles.add(t)
                return 0
            stack_.add(t)
            n, pred = 1, None
            for b in blockers[t]:
                if b in skip:
                    continue
                v = go(b, stack_) + 1
                if v > n:
                    n, pred = v, b
            stack_.discard(t)
            memo[t], best_pred[t] = n, pred
            return n

        for t in blockers:
            if t not in skip:
                go(t, set())
        return memo, best_pred

    def path(skip):
        memo, pred = longest(skip)
        if not memo:
            return [], memo
        tip = max(sorted(memo), key=lambda t: memo[t])
        out = []
        while tip and tip not in out:
            out.append(tip)
            tip = pred.get(tip)
        return list(reversed(out)), memo

    full, memo = path(set())
    done = {t["id"] for t in tasks if t["status"] == "done"}
    remaining, _ = path(done)
    return edges, {t: memo.get(t, 1) - 1 for t in blockers}, full, remaining, sorted(cycles), missing


def board(ctx, project):
    need_project(ctx, project)
    notes = _notes(ctx, project)
    tasks = [_task_row(n) for n in notes if n["fm"].get("type") == "task" and _task_id(n)]
    tasks.sort(key=lambda t: (t["wave"] if isinstance(t["wave"], int) else 99, t["id"]))
    ids = {t["id"] for t in tasks}
    spool = uispool.spool_tasks(project)
    for t in tasks:
        sp = spool.get(t["id"])
        starts = [s["start"] for s in sp["spans"].values()] if sp else []
        ends = [s["end"] for s in sp["spans"].values() if s["end"]] if sp else []
        running = bool(sp) and any(s["end"] is None for s in sp["spans"].values())
        t["actual"] = {"start": min(starts), "end": None if running else max(ends)} if starts else None
    stories = [{"id": os.path.basename(n["rel"])[:-3], "title": n["title"], "epic": vault.link_target(n["fm"].get("epic")), "status": n["fm"].get("status") or "todo"}
               for n in notes if n["fm"].get("type") == "story"]
    epics = [{"id": os.path.basename(n["rel"])[:-3], "title": n["title"], "status": n["fm"].get("status") or "todo"} for n in notes if n["fm"].get("type") == "epic"]
    for s in stories:
        s["tasks"] = [t["id"] for t in tasks if t["story"] == s["id"]]
        s["counts"] = _counts([t for t in tasks if t["story"] == s["id"]])
    for e in epics:
        e["stories"] = [s["id"] for s in stories if s["epic"] == e["id"]]
        e["counts"] = _counts([t for t in tasks if t["epic"] == e["id"]])
    edges, depth, full, remaining, cycles, missing = _graph(tasks)
    status = {t["id"]: t["status"] for t in tasks}
    for t in tasks:
        t["depth"] = depth.get(t["id"], 0)
        t["ready"] = t["status"] == "todo" and all(status.get(b) == "done" for b in t["blocked_by"] if b in ids) and not t["needs_user"]
    return {"project": project, "tasks": tasks, "stories": stories, "epics": epics, "counts": _counts(tasks), "edges": edges,
            "critical_path": full, "critical_remaining": remaining, "cycles": cycles, "missing_blockers": missing, "now": ctx.now()}


# ---------------------------------------------------------------- live

_STATUS_LANE = re.compile(r"^lane(\d+): (\S+) \(tier (\d+)\) running$")


def _lanes_status(cfg, project):
    path = os.path.join(common.vault_forge(cfg), project, "lanes", "_status.md")
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.read().replace("\r\n", "\n").split("\n")
    except OSError:
        return None
    out = {"busy": None, "total": None, "stopped": None, "paused_until": None, "lanes": {}, "refused": [], "needs_you": [], "other": []}
    needs = False
    for ln in lines:
        s = ln.strip()
        m = re.match(r"^lanes busy: (\d+)/(\d+)$", s)
        if m:
            out["busy"], out["total"] = int(m.group(1)), int(m.group(2))
        elif s.startswith("stopped:"):
            out["stopped"] = s.split(":", 1)[1].strip()[:40]
        elif s.startswith("paused until:"):
            try:
                out["paused_until"] = float(s.split(":", 1)[1])
            except ValueError:
                pass
        elif _STATUS_LANE.match(s):
            n, t, tier = _STATUS_LANE.match(s).groups()
            out["lanes"][int(n)] = {"task": t, "tier": int(tier)}
        elif s.startswith("refused:"):
            out["refused"].append(common.redact(s[8:].strip(), 160))
        elif s == "## Needs you":
            needs = True
        elif needs and s.startswith("- "):
            m = re.match(r"^- (\S+?): (.*)$", s)
            out["needs_you"].append({"task": m.group(1), "reason": common.redact(m.group(2), 160)} if m else {"task": "", "reason": common.redact(s[2:], 160)})
        elif s:
            out["other"].append(common.redact(s, 160))
    return out


def _lane_rows(cfg, project, spool, now):
    """Lane rows from `lane.state` points when present, else from lanes/_status.md. Idle reason is `unknown` unless something says why."""
    pts = [p for sp in spool.values() for p in sp["points"] if p["name"] == "lane.state" and "lane" in p["attrs"]]
    if pts:
        latest = {}
        for p in sorted(pts, key=lambda p: p["ts"]):
            latest[int(p["attrs"]["lane"])] = p
        return [{"lane": n, "state": p["attrs"].get("status", "unknown"), "task": p["attrs"].get("task_id"), "reason": p["attrs"].get("reason") or "unknown",
                 "since": p["ts"], "idle_s": int(now - p["ts"]), "source": "lane.state"} for n, p in sorted(latest.items())], None
    st = _lanes_status(cfg, project)
    if not st or st["total"] is None:
        return [], st
    reason = "usage_limit" if st["paused_until"] else "drained" if st["stopped"] else "unknown"
    rows = []
    for n in range(1, st["total"] + 1):
        if n in st["lanes"]:
            rows.append({"lane": n, "state": "busy", "task": st["lanes"][n]["task"], "tier": st["lanes"][n]["tier"], "reason": None, "since": None, "idle_s": None, "source": "_status.md"})
        else:
            rows.append({"lane": n, "state": "idle", "task": None, "reason": reason, "since": None, "idle_s": None, "source": "_status.md"})
    return rows, st


def _step_label(name):
    return name[5:] if name and name.startswith("node.") else name


def live(ctx, project):
    need_project(ctx, project)
    now = ctx.now()
    spool = uispool.spool_tasks(project)
    runner = uispool.runner_states(project)
    tasks, alerts = [], []
    for tid in sorted(set(spool) | set(runner)):
        sp = spool.get(tid, {"spans": {}, "points": [], "last_ts": 0.0})
        spans = list(sp["spans"].values())
        open_ = [s for s in spans if s["end"] is None]
        st = runner.get(tid)
        runner_active = bool(st) and bool(st.get("stage")) and st.get("stage") not in ENDED_STATES
        if not open_ and not runner_active:
            continue
        root = next((s for s in open_ if s["name"] == "task"), None)
        started = (root or min(open_, key=lambda s: s["start"]))["start"] if open_ else (st or {}).get("mtime", now)
        stepish = [s for s in open_ if s["name"] not in ("task",) and not s["name"].startswith(("tool.", "model.call"))]
        step = max(stepish, key=lambda s: s["start"]) if stepish else None
        act = [s for s in open_ if s["name"].startswith(("tool.", "model.call"))]
        activity = max(act, key=lambda s: s["start"]) if act else None
        hbs = [s["hb"] for s in open_ if s["attrs"].get("forge.hb")]
        hb_age = int(now - max(hbs)) if hbs else None
        stale = any(uispool.is_stale(s, now) for s in open_)
        last_activity = max(sp["last_ts"], (st or {}).get("mtime", 0))
        idle_s = int(now - last_activity) if (runner_active and not open_ and last_activity) else None
        cand = root or step or activity or (spans[-1] if spans else None)
        trace = cand["trace_id"] if cand else None
        row ={"id": tid, "step": _step_label(step["name"]) if step else ((st or {}).get("stage")), "activity": activity["name"] if activity else None,
               "elapsed_s": int(now - started), "hb_age_s": hb_age, "stale": stale, "owner_dead": any(uispool.owner_dead(s) for s in open_),
               "idle_s": idle_s, "tool_calls": sum(1 for s in spans if s["name"].startswith("tool.")),
               "retries": max([int(s["attrs"].get("attempt", 1)) - 1 for s in spans if s["name"].startswith(("node.", "step.", "model.call"))] + [0]),
               "fix_round": (st or {}).get("fix_round", 0), "attempt": (st or {}).get("attempt"), "stage": (st or {}).get("stage"),
               "trace_id": trace, "runner": {k: v for k, v in (st or {}).items() if k != "mtime"} if st else None}
        tasks.append(row)
        if stale:
            alerts.append({"kind": "stale", "task": tid, "text": f"{tid}: no heartbeat for {hb_age // 60} min (STALE after {events.STALE_S // 60})", "since": now - (hb_age or 0)})
        if idle_s is not None and idle_s > IDLE_ALERT_S:
            alerts.append({"kind": "idle", "task": tid, "text": f"{tid}: runner at {st['stage']} with no activity for {idle_s // 60} min", "since": last_activity})
    day = now - 86400
    for tid, sp in spool.items():
        for p in sp["points"]:
            if p["name"] == "quota.limit_hit" and p["ts"] >= day:
                alerts.append({"kind": "quota", "task": tid, "text": f"{tid}: quota limit hit on {p['attrs'].get('route', '?')}", "since": p["ts"],
                               "reset_at": p["attrs"].get("reset_at")})
        waits = {p["id"]: p for p in sp["points"] if p["name"] == "gate.wait"}
        done = {p["parent"] for p in sp["points"] if p["name"] == "gate.decided"}
        for pid, p in waits.items():
            if pid not in done and p["id"] not in done:
                alerts.append({"kind": "gate", "task": tid, "text": f"{tid}: waiting at gate {p['attrs'].get('decision', '?')}", "since": p["ts"]})
    lanes, status = _lane_rows(ctx.cfg, project, spool, now)
    for item in (status or {}).get("needs_you", []):
        alerts.append({"kind": "gate", "task": item["task"], "text": f"{item['task']}: needs you: {item['reason']}", "since": None})
    for text in (status or {}).get("refused", []):
        alerts.append({"kind": "refused", "task": None, "text": text, "since": None})
    alerts.sort(key=lambda a: (a["since"] is None, -(a["since"] or 0)))
    return {"project": project, "now": now, "tasks": tasks, "lanes": lanes, "alerts": alerts,
            "lane_status": {k: v for k, v in (status or {}).items() if k in ("busy", "total", "stopped", "paused_until")} or None,
            "stale_after_s": events.STALE_S}


# ---------------------------------------------------------------- one Task

def _find_task(ctx, project, tid):
    notes = _notes(ctx, project)
    for n in notes:
        if n["fm"].get("type") == "task" and _task_id(n) == tid:
            return n
    raise NotFound(f"no such task: {tid!r}")


def _timeline(spans, points):
    by = {s["id"]: s for s in spans}

    def depth(s, seen=()):
        d = 0
        while s.get("parent") in by and s["parent"] not in seen:
            seen += (s["parent"],)
            s = by[s["parent"]]
            d += 1
        return d

    rows = []
    for s in sorted(spans, key=lambda s: s["start"]):
        a = s["attrs"]
        rows.append({"id": s["id"], "parent": s["parent"], "name": s["name"], "depth": depth(s), "start": s["start"], "end": s["end"],
                     "dur_s": round((s["end"] or s["start"]) - s["start"], 3) if s["end"] else None, "running": s["end"] is None,
                     "outcome": a.get("outcome"), "attrs": {k: v for k, v in a.items() if not k.startswith(("forge.hb", "openinference", "llm."))}})
    pts = [{"id": p["id"], "parent": p["parent"], "name": p["name"], "ts": p["ts"], "attrs": p["attrs"]} for p in sorted(points, key=lambda p: p["ts"])]
    return rows, pts


def task(ctx, project, tid):
    need_project(ctx, project)
    n = _find_task(ctx, project, tid)
    row = _task_row(n)
    sp = uispool.spool_tasks(project).get(tid, {"spans": {}, "points": []})
    timeline, points = _timeline(list(sp["spans"].values()), sp["points"])
    traces = []
    for s in sorted(sp["spans"].values(), key=lambda s: s["start"]):
        if s["trace_id"] and s["trace_id"] not in traces:
            traces.append(s["trace_id"])
    st = uispool.runner_states(project).get(tid)
    attempts = [r for r in timeline if r["name"].startswith("node.")]
    return {"project": project, "task": row, "runner": ({k: v for k, v in st.items() if k != "mtime"} if st else None), "timeline": timeline, "points": points,
            "tool_calls": sum(1 for r in timeline if r["name"].startswith("tool.")), "node_runs": len(attempts),
            "retries": max([int(r["attrs"].get("attempt", 1)) - 1 for r in attempts] + [0]),
            "traces": traces, "phoenix_url": ctx.phoenix_url(project, traces[-1]) if traces else None, "controls": {"enabled": True},
            "note_sha": vault.sha256_file(n["path"])}


# ---------------------------------------------------------------- orchestration, planned vs actual

def _descends(by, s, ancestor_id):
    seen = set()
    while s and s["id"] not in seen:
        if s["id"] == ancestor_id:
            return True
        seen.add(s["id"])
        s = by.get(s.get("parent"))
    return False


def _applies(n, tier, work_class):
    """Does the node's `when` condition hold for this Task? (irreversible_in_diff is only known at run time: treated as applicable.)"""
    w = n.get("when")
    return not ((w == "tier_4" and tier != 4) or (w == "not_tier_4" and tier == 4) or (w == "not_spike" and work_class == "spike"))


def orchestration(ctx, project, tid=None):
    need_project(ctx, project)
    loaded = orch.load(project, tid, cfg=ctx.cfg)
    out = {"project": project, "task": tid, "merged": loaded["merged"], "levels": loaded["levels"], "problems": loaded["problems"],
           "validation": loaded["validation"], "digest": loaded["digest"], "approved": loaded["approved"], "table": orch.render_table(loaded["merged"]),
           "schema": orch.schema(), "edit": _edit_state(ctx, project, tid)}
    if tid:
        trow = _task_row(_find_task(ctx, project, tid))
        sp = uispool.spool_tasks(project).get(tid, {"spans": {}, "points": []})
        spans = list(sp["spans"].values())
        by = {s["id"]: s for s in spans}
        st = uispool.runner_states(project).get(tid) or {}
        hist = st.get("history", [])
        rows = []
        orch_run = bool(st.get("orch_digest"))  # a run the orchestration drives names its spans and history after the node id
        for n in loaded["merged"]["nodes"]:
            legacy = STAGES.get(n["id"])
            names = {n["id"], legacy} - {None}  # a run before the orchestration used the capitalised stage names
            stage = n["id"] if (orch_run or legacy is None) else legacy
            runs = [h for h in hist if h[0] in names]
            node_spans = [s for s in spans if s["name"] in {f"node.{x}" for x in names}]
            calls = [s for s in spans if s["name"] == "model.call" and any(_descends(by, s, ns["id"]) for ns in node_spans)]
            models = sorted({s["attrs"].get("model") for s in calls if s["attrs"].get("model")})
            routes = sorted({s["attrs"].get("route") for s in calls if s["attrs"].get("route")})
            running = any(s["end"] is None for s in node_spans)
            if not _applies(n, trow["tier"], trow["work_class"]):
                status = "not applicable to this task"
            elif running:
                status = "running"
            elif runs:
                status = "done"
            elif st.get("stage") in names:
                status = "next"
            elif not (orch_run or legacy):
                status = "not run by the runner yet"
            else:
                status = "pending"
            diffs = []
            want = (n.get("agent") or {}).get("model")
            if want and models and not any(want in m for m in models):
                diffs.append(f"planned model {want}, ran {', '.join(models)}")
            rows.append({"id": n["id"], "kind": n["kind"], "planned": orch._agent_cell(n), "stage": stage, "status": status,
                         "actual": {"runs": len(runs), "outcome": runs[-1][1] if runs else None, "seconds": round(sum(h[2] for h in runs), 1), "models": models, "routes": routes},
                         "differs": diffs})
        out["actual"] = rows
        out["runner_stage"] = st.get("stage")
    return out


# ---------------------------------------------------------------- roles, skill

def roles(ctx, project):
    need_project(ctx, project)
    b = board(ctx, project)
    lv = live(ctx, project)
    merged = orch.load(project, cfg=ctx.cfg)["merged"]
    out = uiroles.build(ctx.cfg, project, b["tasks"], merged, live_ids={t["id"] for t in lv["tasks"]})
    root = os.path.join(common.vault_forge(ctx.cfg), project)
    out.update(note_sha=vault.sha256_file(os.path.join(root, "Roles.md")), approved=orchsave.project_approved(ctx.cfg, project),
               pending_change=rolesedit.pending_of(ctx.cfg, project), labels=list(uiroles.LABELS),
               editable=[{"id": t["id"], "title": t["title"], "status": t["status"], "roles": t["roles"], "skills": t["skills"],
                          "verify_skills": t["verify_skills"], "note_sha": vault.sha256_file(os.path.join(root, t["rel"]))} for t in b["tasks"]])
    return out


def skills_search(ctx, q, top=10):
    """/api/skills/search: skills ranked for a need, from the verified local store (the same code as `bin/skills search`)."""
    if not isinstance(q, str) or not q.strip() or len(q) > 200:
        raise ValueError("q= is required (at most 200 characters)")
    try:
        index = skillslib.load_index(skillslib.settings(ctx.cfg)["store"])
        hits = skillslib.search(index, q, max(1, min(int(top or 10), 25)))
    except (skillslib.SkillError, OSError) as ex:
        raise NotFound(str(ex)[:160])
    return {"query": q, "hits": [{k: h.get(k) for k in ("key", "score", "words", "license", "description")} for h in hits]}


def skills_role(ctx, name, top=5):
    """/api/skills/role: the nearest catalog roles for a name (the same code as `bin/skills role`)."""
    if not isinstance(name, str) or not name.strip() or len(name) > 200:
        raise ValueError("name= is required (at most 200 characters)")
    try:
        index = skillslib.load_index(skillslib.settings(ctx.cfg)["store"])
        got = skillslib.nearest_roles(index, name, max(1, min(int(top or 5), 10)))
    except (skillslib.SkillError, OSError) as ex:
        raise NotFound(str(ex)[:160])
    return {"name": name, "roles": [{k: r.get(k) for k in ("row", "role", "category", "score", "status", "gap_note", "skills")} for r in got]}


def _edit_state(ctx, project, tid):
    """What the editor needs besides the pipeline: the notes' hashes (the write guard), any pending change, open proposals, the prompt in force per node."""
    root = os.path.join(common.vault_forge(ctx.cfg), project)
    task_note = vault.find_task_note(ctx.cfg, project, tid) if tid else None
    ld = orch.load(project, tid, cfg=ctx.cfg)
    nodes = ld["merged"].get("nodes", [])
    glob, proj, tsk = ld["levels"]["global"], ld["levels"]["project"], ld["levels"]["task"]
    return {"project_sha": vault.sha256_file(os.path.join(root, "Orchestration.md")), "task_sha": vault.sha256_file(task_note) if task_note else None,
            "above": {"project": glob, "task": orch.merge([glob, proj, None])[0]}, "origins": {"project": orch.origins([glob, proj]), "task": orch.origins([glob, proj, tsk])},
            "project_level": orch.merge([glob, proj, None])[0],
            "pending": {"project": orchsave.pending_of(ctx.cfg, project, "project"), "task": orchsave.pending_of(ctx.cfg, project, "task", tid) if tid else None},
            "proposals": orchsave.list_proposals(),
            "prompts": [{k: p[k] for k in ("node", "kind", "source", "sha")} for p in (prompts.info(ctx.cfg, project, n["id"], n["kind"]) for n in nodes if n.get("kind") in prompts.KINDS)]}


def prompt(ctx, project, node):
    """/api/prompt: the instruction text of one node, which copy is in force, both texts and the project copy's hash."""
    need_project(ctx, project)
    n = next((x for x in orch.load(project, cfg=ctx.cfg)["merged"].get("nodes", []) if x.get("id") == node), None)
    if not n or n.get("kind") not in prompts.KINDS:
        raise NotFound(f"no editable prompt for node {node!r}")
    return prompts.info(ctx.cfg, project, node, n["kind"])


def skill(ctx, key):
    if not isinstance(key, str) or not re.match(r"^[\w.-]+/[\w.-]+:[\w./-]+$", key):
        raise NotFound("not a skill key")
    info = uiroles.skill_info(ctx.cfg, key, with_text=True)
    if info.get("error") and info.get("hash_ok") is not True:
        if info["hash_ok"] is False:
            raise ValueError(info["error"])
        raise NotFound(info["error"])
    return info


# ---------------------------------------------------------------- history

def _minutes(spans):
    return round(sum((s["end"] - s["start"]) for s in spans if s["end"]) / 60, 1)


def history(ctx, project):
    need_project(ctx, project)
    spool = uispool.spool_tasks(project)
    rows = uispool.ledger_rows(project)
    tiers = {}
    for n in _notes(ctx, project):
        if n["fm"].get("type") == "task" and _task_id(n):
            tiers[_task_id(n)] = n["fm"].get("tier")
    per_task = []
    for tid in sorted(set(spool) | {r["task"] for r in rows if r.get("task")}):
        sp = spool.get(tid, {"spans": {}, "points": []})
        steps = sorted((s for s in sp["spans"].values() if s["name"].startswith("step.") and s["end"] and not s["attrs"].get("forge.backfill")), key=lambda s: s["start"])
        builds = [s for s in steps if s["name"] == "step.build"]
        fixes = [s for s in steps if s["name"] == "step.fix"]
        mine = [r for r in rows if r.get("task") == tid]
        b_att = {r.get("attempt") for r in mine if r.get("phase") == "build"}
        f_att = {r.get("attempt") for r in mine if r.get("phase") == "fix"}
        per_task.append({"task": tid, "tier": tiers.get(tid), "first_build_min": _minutes(builds[:1]) if builds else None,
                         "reruns_min": _minutes(builds[1:]) if builds else None, "fix_min": _minutes(fixes) if fixes else None,
                         "build_attempts": len(b_att), "fix_rounds": len(f_att), "resumes": sum(1 for r in mine if r.get("outcome") == "resumed"),
                         "minutes_from_spool": bool(steps)})
    by_tier = {}
    for r in per_task:
        t = by_tier.setdefault(str(r["tier"]), {"first_build_min": 0.0, "reruns_min": 0.0, "fix_min": 0.0, "tasks": 0})
        t["tasks"] += 1
        for k in ("first_build_min", "reruns_min", "fix_min"):
            t[k] = round(t[k] + (r[k] or 0), 1)
    stalls = []
    for tid, sp in spool.items():
        calls = sorted((s for s in sp["spans"].values() if s["name"] == "model.call"), key=lambda s: s["start"])
        for p in sp["points"]:
            if p["name"] != "quota.limit_hit":
                continue
            nxt = next((c for c in calls if c["start"] > p["ts"]), None)
            stalls.append({"task": tid, "route": p["attrs"].get("route"), "model": p["attrs"].get("model"), "start": p["ts"], "reset_at": p["attrs"].get("reset_at"),
                           "minutes_until_next_call": round((nxt["start"] - p["ts"]) / 60, 1) if nxt else None})
    stalls.sort(key=lambda s: s["start"])
    routes = {}
    for r in rows:
        k = r.get("route") or "?"
        a = routes.setdefault(k, {"route": k, "calls": 0, "tokens": 0, "pass": 0, "models": set()})
        a["calls"] += 1
        a["tokens"] += sum(int(r.get(f) or 0) for f in ("in", "out", "cache_read", "cache_write"))
        a["pass"] += 1 if r.get("outcome") == "pass" else 0
        if r.get("model"):
            a["models"].add(r["model"])
    mins = {}
    for sp in spool.values():
        for s in sp["spans"].values():
            if s["name"] == "model.call" and s["end"] and not s["attrs"].get("forge.backfill") and s["attrs"].get("route"):
                m = mins.setdefault(s["attrs"]["route"], [0.0, 0])
                m[0] += s["end"] - s["start"]
                m[1] += 1
    by_route = [{"route": a["route"], "calls": a["calls"], "tokens": a["tokens"], "pass_rate": round(a["pass"] / a["calls"], 3) if a["calls"] else None,
                 "minutes": round(mins[a["route"]][0] / 60, 1) if a["route"] in mins else None, "timed_calls": mins.get(a["route"], [0, 0])[1],
                 "models": sorted(a["models"])} for a in sorted(routes.values(), key=lambda a: a["route"])]
    return {"project": project, "per_task": per_task, "by_tier": by_tier, "quota_stalls": stalls, "by_route": by_route,
            "notes": {"minutes": "minutes come from finished spans in the spool; Tasks that finished before the event layer have counts only, until `bin/obs backfill`"}}


# ---------------------------------------------------------------- projects, activity

def projects(ctx):
    out = []
    for name in vault.projects(ctx.cfg):
        notes = _notes(ctx, name)
        out.append({"name": name, "tasks": sum(1 for n in notes if n["fm"].get("type") == "task"),
                    "has_roles": any(n["rel"] == "Roles.md" for n in notes), "has_orchestration": any(n["rel"] == "Orchestration.md" for n in notes)})
    return {"projects": out, "read_only": False, "now": ctx.now()}


def activity_path():
    return os.path.join(events._state_root(), "ui", "activity.jsonl")


def activity_append(action, target="", outcome="ok"):
    """The server's own log: its start and stop, and every write the UI makes (action, target, outcome: names only). No content, ever."""
    try:
        p = activity_path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a") as f:
            f.write(json.dumps({"ts": round(time.time(), 3), "action": action[:40], "target": target[:80], "outcome": outcome[:40]}) + "\n")
    except OSError as ex:
        common.log_error("uidata.activity", ex)


def activity(ctx, project=None, limit=200):
    rows = []
    try:
        with open(activity_path()) as f:
            for line in f.readlines()[-limit:]:
                try:
                    r = json.loads(line)
                    rows.append({k: r.get(k) for k in ("ts", "action", "target", "outcome")})
                except ValueError:
                    continue
    except OSError:
        pass
    return {"entries": list(reversed(rows)), "now": ctx.now()}
