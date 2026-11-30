"""The scheduler: one long-running process per project that decides what runs next and starts `bin/runner` for it. Standard library only.

No model chooses what runs. A Task is ready when its note says `todo`, every `blocked_by` is `done` (and every blocker with a `data_gate`
passes the project's `gate_check`), it is not `needs_user`, and a lane and its tier cap are free. Each lane runs one `bin/runner` (one Task).
What it keeps from the compendium's lane driver, and what changed on purpose, is in forge-v2-slice2-handoff.md (D1 to D16).

    Lanes(project, cfg, ...).tick()       one pass: inbox, reap, checks, gates, recovery, escalations, launches, lane states, status
    parse_reset(text, now, tz)            "resets at 2:30 pm (Asia/Kolkata)" -> epoch seconds in the future, or None
    child_env(...)                        the allow-listed environment a runner gets

State that must survive a restart (pause, usage limit, pending escalations, counters, the lanes in flight) is saved in
$FORGE_STATE_DIR/lanes/<project>/state.json. Commands arrive as JSON files in .../inbox/ and leave in .../inbox/done/ with the outcome.
"""
import contextlib, datetime, fcntl, hashlib, json, os, re, signal, subprocess, threading, time
from zoneinfo import ZoneInfo

from . import budget, common, events, lanechores, ledger, orchestration, reap, runner, tasknote, vault

MAX_LANE_RELAUNCHES = 2
TICK_S, INBOX_S, STATUS_S = 30.0, 5.0, 300.0
LLM_LOOP_S = 60.0   # the improvement loop's own pass is started at most this often
CHECKS_EVERY_S, GATE_CACHE_S, GATE_TIMEOUT_S = 6 * 3600.0, 60.0, 20
USAGE_BACKOFF_S = 900.0
ESCALATION_BACKOFF = (900.0, 3600.0)
MAX_ESCALATION_CALL_FAILURES = 3
TASK_TIMEOUT_S = 7200.0
NOTE_CAP, TAIL_CAP, COUNTS_MAX = 6000, 4000, 20
DECISIONS = ("retry", "re-tier", "split", "re-spec", "park")
ID_RE = re.compile(r"^[A-Za-z]+-\d+[a-z]?(?=-|$)")
RESET_RE = re.compile(r"resets?\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*([ap]m)?(?:\s*\(([A-Za-z_]+(?:/[A-Za-z_+-]+)+|UTC)\))?", re.I)
KEEP_ENV = {"PATH", "HOME", "TERM", "LANG", "USER", "TMPDIR"}  # TMPDIR: /tmp in WSL is RAM-backed and small; a project can point it at disk
DROP_ENV = {"OPENAI_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY"}
DROP_PREFIX = ("ANTHROPIC_", "ZAI_", "OPENAI_", "OPENROUTER_")
DROP_SUFFIX = ("_KEY", "_TOKEN", "_SECRET")
GIT_ENV = {"GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"}
BASH_TIMEOUT_MS = "3600000"


# ---- pure helpers

def parse_reset(text, now, tz=None):
    """When a usage limit lifts, from text like "reset at 2:30 pm (Asia/Kolkata)", "resets 7pm" or "resets 14:30". Epoch seconds, always in
    the future (a time already past today means tomorrow), or None when the text names no usable time. `tz` is the zone used when the text
    names none (default: this machine's)."""
    m = RESET_RE.search(text or "")
    if not m:
        return None
    hour, minute, ampm, zone = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").lower(), m.group(4)
    if m.group(2) is None and not ampm:
        return None  # a bare number is not a time
    if ampm:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if ampm == "pm" else 0)
    if hour > 23 or minute > 59:
        return None
    try:
        zi = ZoneInfo(zone) if zone else (tz or datetime.datetime.now().astimezone().tzinfo)
    except Exception:
        zi = tz or datetime.datetime.now().astimezone().tzinfo
    local = datetime.datetime.fromtimestamp(now, zi)
    at = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if at.timestamp() <= now:
        at = (local + datetime.timedelta(days=1)).replace(hour=hour, minute=minute, second=0, microsecond=0)
    return at.timestamp()


def child_env(base=None, extra_allow=(), nvm_bin=None, timeouts=True):
    """The environment for a runner or an escalation call: an allow-list (PATH HOME TERM LANG USER, FORGE_*, XDG_*, the git identity, the
    project's own names), then no API key, no foreign-provider variable and nothing ending in _KEY, _TOKEN or _SECRET."""
    base = dict(os.environ if base is None else base)
    allow = KEEP_ENV | GIT_ENV | set(extra_allow)
    env = {k: v for k, v in base.items() if k in allow or k.startswith(("XDG_", "FORGE_"))}
    for k in list(env):
        if k in DROP_ENV or k.startswith(DROP_PREFIX) or k.endswith(DROP_SUFFIX):
            del env[k]
    if nvm_bin:
        env["PATH"] = nvm_bin + os.pathsep + env.get("PATH", "")
    if timeouts:
        env["BASH_DEFAULT_TIMEOUT_MS"] = env["BASH_MAX_TIMEOUT_MS"] = BASH_TIMEOUT_MS
    return env


def newest_nvm_bin(home=None):
    base = os.path.join(home or os.path.expanduser("~"), ".nvm", "versions", "node")
    with contextlib.suppress(OSError):
        dirs = sorted(d for d in os.listdir(base) if os.path.isdir(os.path.join(base, d, "bin")))
        if dirs:
            return os.path.join(base, dirs[-1], "bin")
    return None


def parse_decision(text):
    """The decision word of a reply, or None. The DECISION line starts its own line, after the ranked hypotheses (parse_reply)."""
    return (parse_reply(text) or {}).get("word")


HYPOTHESIS = re.compile(r"^\s*(\d+)[.)]\s+(\S.*)$")


def parse_reply(text):
    """The escalation call's reply (C2) as {hypotheses, word, cause, why, change}, or None when it has no DECISION line at the start of a line
    or fewer than 2 / more than 3 numbered hypotheses before it. CAUSE is `CAUSE: <one of the five> - <why>`; CHANGE says what is different
    next time. A reply without ranked hypotheses is unparseable: it goes to the PO, never to a retry."""
    lines = (text or "").splitlines()
    at = next((i for i, l in enumerate(lines) if re.match(r"^DECISION:\s*[A-Za-z-]+", l)), None)
    if at is None:
        return None
    hyps = [m.group(2).strip() for m in map(HYPOTHESIS.match, lines[:at]) if m]
    if not 2 <= len(hyps) <= 3:
        return None
    out = {"hypotheses": hyps, "word": re.match(r"^DECISION:\s*([A-Za-z-]+)", lines[at]).group(1).lower(), "cause": None, "why": "", "change": ""}
    for l in lines[at + 1:]:
        m = re.match(r"^(CAUSE|CHANGE):\s*(.*)$", l)
        if not m:
            continue
        if m.group(1) == "CHANGE":
            out["change"] = out["change"] or m.group(2).strip()
        elif out["cause"] is None:
            body = m.group(2).strip()
            cause = next((c for c in budget.CAUSES if body.lower().startswith(c)), None)
            out["cause"] = cause or ""
            out["why"] = re.sub(r"^[\s:;,.\-–—]+", "", body[len(cause):]) if cause else body
    return out


def lock_free(rundir):
    """True when no runner holds this Task's lock (the kernel drops a dead process's lock, so this is the liveness test)."""
    path = runner.lock_path(rundir)
    if not os.path.exists(path):
        return True
    fd = os.open(path, os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False
    finally:
        os.close(fd)


def task_id(path, fm):
    if fm.get("id"):
        return str(fm["id"])
    m = ID_RE.match(os.path.basename(path)[:-3] if path.endswith(".md") else os.path.basename(path))
    return m.group(0) if m else None


def view(n):
    """One Task note as the scheduler needs it (None for anything that is not a Task note)."""
    fm = n["fm"]
    tid = task_id(n["path"], fm)
    if fm.get("type") != "task" or not tid:
        return None
    bb = fm.get("blocked_by") or []
    base = os.path.basename(n["path"])[:-3]
    return {"id": tid, "path": n["path"], "fm": fm, "status": str(fm.get("status", "todo")), "tier": fm.get("tier") if isinstance(fm.get("tier"), int) else 2,
            "blocked_by": [str(x) for x in (bb if isinstance(bb, list) else [bb]) if x], **vault.lane_fields(fm),
            "slug": re.sub(r"[^a-z0-9]+", "-", base[len(tid):].lower()).strip("-") or "task"}


# ---- adapters (the real ones; tests pass fakes)

class RealClock:
    def now(self):
        return time.time()

    def sleep(self, s):
        time.sleep(s)


class Handle:
    """A started runner: poll() is None while it runs, then its exit code."""

    def __init__(self, popen=None, pid=None):
        self.p, self.pid = popen, popen.pid if popen else pid

    def poll(self):
        if self.p is not None:
            return self.p.poll()
        try:
            os.kill(self.pid, 0)
            with open(f"/proc/{self.pid}/stat") as f:
                return None if f.read().rsplit(")", 1)[1].split()[0] != "Z" else 1
        except (OSError, IndexError):
            return 1  # adopted after a restart: the runner's own state says how it ended

    def kill(self):
        with contextlib.suppress(OSError):
            os.killpg(self.pid, signal.SIGKILL)


class Launcher:
    def start(self, argv, env, cwd, log):
        out = open(log, "a")
        return Handle(subprocess.Popen(argv, cwd=cwd, env=env, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True))


class Opus:
    """`claude -p --model opus` with tools off, on the subscription. (exit code, text)."""

    def ask(self, prompt, cwd, env):
        try:
            r = subprocess.run(["claude", "-p", "--model", "opus", "--output-format", "json", "--tools", ""], input=prompt, capture_output=True,
                               text=True, cwd=cwd, env=env, timeout=1800)
        except (OSError, subprocess.TimeoutExpired):
            return 1, ""
        try:
            return r.returncode, json.loads(r.stdout)["result"] if r.returncode == 0 else ""
        except (ValueError, KeyError, TypeError):
            return 1, ""


def run_argv(argv, cwd, env, timeout):
    try:
        r = subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        return r.returncode, r.stdout
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""


class GitWorkspace:
    """A working folder and branch for a Task: a git worktree beside the repo (default) or one of the project's lane clones."""

    def __init__(self, lane_cfg):
        self.c = lane_cfg

    def prepare(self, task, lane):
        repo = os.path.expanduser(self.c["repo"])
        base, name = self.c.get("base", "main"), os.path.basename(repo.rstrip("/"))
        branch = f"forge/{task['id']}-{task['slug']}"
        git = lambda wt, *a: common.sh(["git", "-C", wt, *a], timeout=120)  # noqa: E731
        if self.c.get("workspace", "worktree") == "clones":
            path = os.path.join(os.path.expanduser(self.c["clones_root"]), f"{name}-lane{lane}")
            if not os.path.isdir(os.path.join(path, ".git")):
                raise ValueError("lane clone missing")
            git(path, "fetch", "-q", "origin")
            have = git(path, "rev-parse", "--verify", "-q", branch)[0] == 0 or git(path, "rev-parse", "--verify", "-q", f"origin/{branch}")[0] == 0
            rc, _, err = git(path, "checkout", "-q", branch) if have else git(path, "checkout", "-q", "-B", branch, f"origin/{base}")
            if rc:
                raise ValueError(f"cannot check out {branch}: {common.redact(err, 120)}")
            return path, branch
        path = os.path.join(os.path.dirname(repo.rstrip("/")), f"{name}-{task['id']}")
        if not os.path.isdir(path):
            have = git(repo, "rev-parse", "--verify", "-q", branch)[0] == 0
            rc, _, err = git(repo, "worktree", "add", "-q", path, *([branch] if have else ["-b", branch, base]))
            if rc:
                raise ValueError(f"cannot add a worktree: {common.redact(err, 120)}")
        return path, branch


def ledger_success_since(project, t):
    """True if a builder or reviewer call succeeded after `t` (epoch): the signal that a usage limit has really lifted."""
    root = os.path.join(os.path.expanduser(os.environ.get("FORGE_STATE_DIR", "~/.local/state/forge")), "usage", ledger.safe(project))
    with contextlib.suppress(OSError):
        for fn in os.listdir(root):
            for row in ledger.read(project, fn[:-6] if fn.endswith(".jsonl") else fn):
                ts = common.parse_iso(row.get("ts"))
                if ts and ts.timestamp() > t and row.get("outcome") == "pass" and row.get("phase") in ("build", "fix", "review", "verify"):
                    return True
    return False


def send(project, cmd, task=None, args=None, by="chat", confirmed=False):
    """Drop one command into the project's inbox (the UI and chat both use this); the scheduler answers within five seconds."""
    d = os.path.join(common.state_dir("lanes", ledger.safe(project)), "inbox")
    os.makedirs(d, exist_ok=True)
    cid = f"{int(time.time() * 1000)}-{os.getpid()}-{os.urandom(3).hex()}"
    rec = {"id": cid, "cmd": cmd, "task": task, "args": args or {}, "by": by, "ts": common.iso(), "confirmed": bool(confirmed)}
    common.write_atomic(os.path.join(d, cid + ".json"), json.dumps(rec))
    return cid


def spawn_llm_loop(bindir):
    """Start `bin/llm-loop tick` detached. It reads the decision counter and starts what is due; it decides nothing here."""
    subprocess.Popen([os.path.join(bindir, "llm-loop"), "tick"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


class Lanes:
    def __init__(self, project, cfg, *, lane_cfg=None, clock=None, launcher=None, opus=None, gate_runner=run_argv, checks_runner=None,
                 workspace=None, success_since=ledger_success_since, forge_bin=None, nvm_bin=None, llm_loop=None):
        self.project, self.cfg = project, cfg
        self.lc = lane_cfg if lane_cfg is not None else (cfg.get("lanes", {}).get(project) or {})
        self.clock, self.launcher, self.opus = clock or RealClock(), launcher or Launcher(), opus or Opus()
        self.gate_runner, self.checks_runner, self.success_since = gate_runner, checks_runner or self._real_checks, success_since
        self.workspace = workspace or GitWorkspace(self.lc)
        self.bin = forge_bin or runner.BIN
        self.nvm_bin = nvm_bin if nvm_bin is not None else newest_nvm_bin()
        self.dir = common.state_dir("lanes", ledger.safe(project))
        self.inbox = os.path.join(self.dir, "inbox")
        os.makedirs(os.path.join(self.inbox, "done"), exist_ok=True)
        self.status_rel = f"{project}/lanes/_status.md"
        self.stop_rel = f"{project}/lanes/_stop"
        self.lanes = {}  # task id -> {"lane", "handle", "started", "tier"}
        self.gate_cache = {}  # task id -> (time, result)
        self.lane_states = {}  # lane number -> (status, task, reason): what was last emitted
        self.status_lines = {}  # task id -> ([stage, fix round], line)
        self.now_lines = {}  # task id -> ((ledger mtime, size, needs_user), standup line)
        self.last_status, self.draining, self.doc = 0.0, False, None
        self.llm_loop, self.last_llm_loop = llm_loop, -LLM_LOOP_S
        s = common.read_json(os.path.join(self.dir, "state.json"), {})
        self.s = {"paused_until": 0.0, "usage_limit_hit": False, "limited": [], "pending_escalations": {}, "escalation_failures": {}, "stalled": [],
                  "recovered": [], "paused_tasks": [], "awaiting": [], "refusals": {}, "last_checks": 0.0, "checks_failed": "", "adopt": {}, "relaunch": [], "granted": {},
                  **{k: v for k, v in s.items()}}
        self.adopt()

    # ---- plumbing

    def save(self):
        common.write_atomic(os.path.join(self.dir, "state.json"), json.dumps(self.s, indent=1, default=list))

    def rundir(self, tid):
        return runner.run_dir(self.project, tid)

    def point(self, name, attrs):
        events.point(name, self.project, "_lanes", attrs)

    def conf(self):
        """lanes, lanes_after_limit and tier_caps from the orchestration; the last good one when a note is mid-edit."""
        try:
            got = orchestration.load(self.project, cfg=self.cfg)
            if not got["validation"]:
                self.doc = got["merged"]
        except Exception as ex:
            common.log_error("lanes.conf", ex)
        if self.doc is None:
            self.doc = orchestration.merge([json.load(open(orchestration.default_path()))])[0]
        return self.doc

    def max_lanes(self):
        d = self.conf()
        return int(d.get("lanes_after_limit", 3)) if self.s["usage_limit_hit"] else int(d.get("lanes", 5))

    def tier_caps(self):
        return {int(k): int(v) for k, v in (self.conf().get("tier_caps") or {}).items()}

    def tasks(self):
        out = [t for t in (view(n) for n in vault.list_notes(self.cfg, self.project)) if t]
        return {t["id"]: t for t in sorted(out, key=lambda t: t["id"])}

    def write(self, tid, fields=None, section=None, lines=None):
        try:
            tasknote.update(self.cfg, self.project, tid, fields, section, lines)
            return True
        except tasknote.NoteConflict:
            common.log_error("lanes.write", f"note conflict on {tid}")
            return False

    @property
    def stopped(self):
        return self.draining or os.path.exists(os.path.join(common.vault_forge(self.cfg), self.stop_rel))

    @property
    def paused(self):
        return self.clock.now() < self.s["paused_until"]

    # ---- start up: take over lanes a previous scheduler left running

    def adopt(self):
        for tid, a in list(self.s["adopt"].items()):
            h = Handle(pid=a["pid"])
            if h.poll() is None and not lock_free(self.rundir(tid)):
                self.lanes[tid] = {"lane": a["lane"], "handle": h, "started": a["started"], "tier": a.get("tier", 2), "run_id": a.get("run_id")}
            else:
                del self.s["adopt"][tid]
                self.s["recovered"] = [x for x in self.s["recovered"] if x != tid]

    # ---- one pass

    def tick(self):
        now = self.clock.now()
        self.process_inbox()
        tasks = self.tasks()
        self.reap_lanes(tasks)
        tasks = self.tasks()
        self.maintain_checks()
        self.poll_holds()
        if not self.stopped:
            self.check_gates(tasks)
            if not self.paused:
                self.retry_escalations(tasks)
                self.recover(tasks)
                self.launch(tasks)
        self.emit_lane_states(self.tasks())
        if self.write_status(self.tasks(), force=now - self.last_status >= STATUS_S or self.last_status == 0.0):
            self.last_status = now
        self.start_llm_loop(now)
        self.save()

    def start_llm_loop(self, now):
        """About once a minute, hand the improvement loop its turn. Never waits for it and never lets it stop a tick."""
        if self.llm_loop is None or now - self.last_llm_loop < LLM_LOOP_S:
            return
        self.last_llm_loop = now
        try:
            self.llm_loop(self.bin)
        except Exception as ex:
            common.log_error("lanes.llm_loop", ex)

    # ---- inbox (commands from the UI and chat)

    def process_inbox(self):
        for fn in sorted(os.listdir(self.inbox)):
            path = os.path.join(self.inbox, fn)
            if fn == "done" or not fn.endswith(".json") or not os.path.isfile(path):
                continue
            try:
                with open(path) as f:
                    cmd = json.load(f)
                outcome = self.run_command(cmd)
            except Exception as ex:
                cmd, outcome = {}, f"error: {type(ex).__name__}"
                common.log_error("lanes.inbox", ex)
            self.finish_command(path, fn, cmd, outcome)

    def finish_command(self, path, fn, cmd, outcome):
        try:
            with open(path) as f:
                rec = json.load(f)
        except (OSError, ValueError):
            rec = {}
        rec["outcome"], rec["done_at"] = outcome, common.iso()
        common.write_atomic(os.path.join(self.inbox, "done", fn), json.dumps(rec, indent=1))
        with contextlib.suppress(OSError):
            os.remove(path)
        ok = "done" if outcome == "ok" else "skipped" if outcome.startswith("refused") else "error"
        attrs = {"forge.cmd": str(cmd.get("cmd", "unknown"))[:40], "outcome": ok}
        if cmd.get("task") and re.match(r"^[A-Za-z0-9._-]{1,40}$", str(cmd["task"])):
            attrs["task_id"] = str(cmd["task"])
        self.point("ui.command", attrs)

    def run_command(self, cmd):
        name, tid = cmd.get("cmd"), str(cmd.get("task") or "")
        if name in ("kill", "gate") and cmd.get("confirmed") is not True:
            return f"refused: {name} needs confirmed true"
        if name in ("stop", "drain"):
            self.draining = True
            return "ok"
        tasks = self.tasks()
        if name not in ("kill", "pause", "resume", "relaunch", "tier", "gate"):
            return f"refused: unknown command {name!r}"
        if tid not in tasks:
            return f"refused: no such Task {tid!r}"
        epochs = self.s.setdefault("command_epochs", {})
        epochs[tid] = epochs.get(tid, 0) + 1
        return getattr(self, "cmd_" + name)(tasks[tid], cmd.get("args") or {})

    def cmd_kill(self, t, args):
        self.kill_task(t["id"], "killed")
        self.s["paused_tasks"] = [x for x in self.s["paused_tasks"] if x != t["id"]]
        self.save_state_stopped(t["id"], "killed")
        self.write(t["id"], {"status": "blocked", "blocked_reason": "killed from the UI"})
        return "ok"

    def save_state_stopped(self, tid, reason):
        """Mark a killed runner's saved state Stopped so a later `resume` cannot pick it up half way."""
        rd = self.rundir(tid)
        with contextlib.suppress(OSError, ValueError, TypeError):
            st = runner.load_state(rd)
            if st.stage not in runner.TERMINAL:
                st.stage, st.stop_reason, st.child_pgid = "Stopped", reason, None
                common.write_atomic(os.path.join(rd, "state.json"), json.dumps(runner.asdict(st), indent=1))

    def kill_task(self, tid, reason):
        run = self.lanes.pop(tid, None)
        self.s["adopt"].pop(tid, None)
        if run:
            run["handle"].kill()
            if run.get("run_id"):
                reap.reap_run(run["run_id"], reason, self.project, tid)
        return bool(run)

    def cmd_pause(self, t, args):
        open(os.path.join(self.rundir(t["id"]), "pause"), "w").close()
        return "ok"

    def cmd_resume(self, t, args):
        with contextlib.suppress(OSError):
            os.remove(os.path.join(self.rundir(t["id"]), "pause"))
        if t["id"] in self.s["paused_tasks"]:
            self.s["paused_tasks"].remove(t["id"])
            self.s["relaunch"].append(t["id"])
        return "ok"

    def cmd_relaunch(self, t, args):
        self.kill_task(t["id"], "relaunch")
        for k in ("paused_tasks", "awaiting"):
            self.s[k] = [x for x in self.s[k] if x != t["id"]]
        if t["id"] not in self.s["relaunch"]:
            self.s["relaunch"].append(t["id"])
        return "ok"

    def cmd_tier(self, t, args):
        try:
            tier = int(args.get("tier"))
        except (TypeError, ValueError):
            return "refused: tier must be a number"
        if tier not in self.tier_caps() and tier not in (1, 4):
            return f"refused: tier {tier} is not allowed here"
        if not self.write(t["id"], {"tier": tier}):
            return "error: the note changed, reload"
        rd = self.rundir(t["id"])
        if t["id"] in self.lanes:  # a running Task changes at its next Build or Fix
            common.write_atomic(os.path.join(rd, "tier"), str(tier))
        elif t["status"] in ("blocked", "doing"):
            self.s["awaiting"] = [x for x in self.s["awaiting"] if x != t["id"]]
            self.write(t["id"], {"status": "todo", "blocked_reason": ""})
            self.s.setdefault("restart", []).append(t["id"])
        return "ok"

    def cmd_gate(self, t, args):
        decision = args.get("decision")
        if decision not in ("approve", "reject"):
            return "refused: decision must be approve or reject"
        try:
            ok = runner.decide(self.rundir(t["id"]), decision)
        except runner.Busy:
            return "error: a runner is working on this Task"
        if not ok:
            return "refused: this Task is not waiting at a gate"
        if t["id"] in self.s["awaiting"]:
            self.s["awaiting"].remove(t["id"])
        self.s["relaunch"].append(t["id"])
        return "ok"

    def poll_holds(self):
        """A gate answered or a pause lifted from outside the scheduler (chat, `bin/runner gate`) puts the Task back in the queue."""
        for tid in list(self.s["awaiting"]):
            with contextlib.suppress(OSError, ValueError, TypeError):
                st = runner.load_state(self.rundir(tid))
                if st.stage != "AwaitingGate" or (st.gate or {}).get("decision"):
                    self.s["awaiting"].remove(tid)
                    self.s["relaunch"].append(tid)
        for tid in list(self.s["paused_tasks"]):
            if not os.path.exists(os.path.join(self.rundir(tid), "pause")):
                self.s["paused_tasks"].remove(tid)
                self.s["relaunch"].append(tid)

    # ---- lane exits

    def reap_lanes(self, tasks):
        now = self.clock.now()
        for tid, run in list(self.lanes.items()):
            rc = run["handle"].poll()
            if rc is None and now - run["started"] > float(self.lc.get("task_timeout_s", TASK_TIMEOUT_S)):
                run["handle"].kill()
                if run.get("run_id"):
                    reap.reap_run(run["run_id"], "timeout", self.project, tid)
                rc, timed_out = 124, True
            elif rc is None:
                continue
            else:
                timed_out = False
            del self.lanes[tid]
            self.s["adopt"].pop(tid, None)
            self.on_exit(tasks.get(tid), tid, rc, timed_out)

    def runner_log_tail(self, tid):
        logs = os.path.join(self.rundir(tid), "logs")
        try:
            files = sorted((os.path.join(logs, f) for f in os.listdir(logs)), key=os.path.getmtime)[-3:]
        except OSError:
            files = []
        text = ""
        for f in files:
            with contextlib.suppress(OSError), open(f, errors="replace") as fh:
                text += fh.read()[-TAIL_CAP:] + "\n"
        return text[-TAIL_CAP:]

    def runner_stage(self, tid):
        with contextlib.suppress(OSError, ValueError, TypeError):
            st = runner.load_state(self.rundir(tid))
            return st.stage, st.stop_reason or ""
        return None, ""

    def on_exit(self, t, tid, rc, timed_out=False):
        stage, reason = self.runner_stage(tid)
        if t is None or t["needs_user"]:
            return
        if rc == 0 or stage == "Ready":
            self.mark_success()
            return
        if rc == 4 or stage == "Paused":
            self.s["paused_tasks"].append(tid)
            return
        if rc == 5 or stage == "AwaitingGate":
            if tid not in self.s["awaiting"]:
                self.s["awaiting"].append(tid)
            return
        if rc == 3:  # another runner holds the Task: leave it, the next pass looks again
            return
        if stage is not None and stage not in runner.TERMINAL and stage not in runner.HELD and not timed_out:
            self.runner_died(t, rc, stage)  # killed or crashed between nodes: resume it from its saved state, no escalation
            return
        tail = self.runner_log_tail(tid)
        text = reason + "\n" + tail
        if rc != 0 and re.search(r"usage limit", text, re.I):
            self.usage_limit(tid, text)
            return
        self.escalate(t, "timed out" if timed_out else (reason or f"the runner exited with code {rc}"), tail)

    def runner_died(self, t, rc, stage):
        """A runner that left no end state (killed, OOM, machine restart) is resumed from its saved state, at most MAX_LANE_RELAUNCHES times, then
        hard blocked (D10). Opus is not asked: nothing failed that a decision could change. Every case is written to crashes.log."""
        tid = t["id"]
        with contextlib.suppress(OSError), open(os.path.join(self.dir, "crashes.log"), "a") as f:
            f.write(f"{common.iso()} {tid} exit {rc} at node {stage} (relaunches so far {t['lane_relaunches']})\n")
        if t["lane_relaunches"] >= MAX_LANE_RELAUNCHES:
            self.hard_block(t, f"the runner died {t['lane_relaunches'] + 1} times", f"died at node {stage}", "runner_died")
            return
        self.write(tid, {"lane_relaunches": t["lane_relaunches"] + 1})
        if tid not in self.s["relaunch"]:
            self.s["relaunch"].append(tid)

    def mark_success(self):
        if self.s["usage_limit_hit"] and not self.paused and self.success_since(self.project, self.s["paused_until"]):
            self.s["usage_limit_hit"] = False  # D9: back to the full lane count after the first success past the reset

    # ---- usage limit (D9, D15)

    def usage_limit(self, tid, text):
        now = self.clock.now()
        at = parse_reset(text, now) or self.chore_reset(text, now)
        until = at if at else now + USAGE_BACKOFF_S
        self.s.update(usage_limit_hit=True, paused_until=max(self.s["paused_until"], until))
        if tid not in self.s["limited"]:
            self.s["limited"].append(tid)
        self.point("quota.limit_hit", {"forge.reason": "usage_limit", "reset_at": "parsed" if at else "default"})

    chore_reset_fn = None  # tests can set a replacement; normally lanechores.quota_reset

    def chore_reset(self, text, now):
        """The local model's reading of a message the code parser could not read; its answer goes through the same parser (D15)."""
        fn = type(self).chore_reset_fn
        try:
            got = fn(text) if fn else lanechores.quota_reset(text, self.cfg, self.project)
            return parse_reset(got or "", now)
        except Exception as ex:
            common.log_error("lanes.chore_reset", ex)
            return None

    def responsive_call(self, fn, *args):
        result, errors = [], []
        def work():
            try:
                result.append(fn(*args))
            except BaseException as ex:
                errors.append(ex)
        worker = threading.Thread(target=work, daemon=True)
        worker.start()
        while worker.is_alive():
            worker.join(INBOX_S)
            if worker.is_alive():
                self.process_inbox()
        if errors:
            raise errors[0]
        return result[0]

    # ---- escalation (Opus decides once; D11 redaction)

    def escalate(self, t, issue, tail):
        tid = t["id"]
        if t["escalations"] >= 1:
            self.hard_block(t, "second failure after an Opus decision", issue, "repeat")
            return
        self.write(tid, {"escalations": t["escalations"] + 1})  # counted before the call, so a crash cannot grant a second
        self.s["pending_escalations"].pop(tid, None)
        attempts = "\n".join(common.redact(x, 300) for x in budget.task_history(self.project, tid)) or "none recorded"
        prompt = ("ESCALATION\nA Forge Task's runner stopped. Diagnose it, then decide what happens next. You have no tools and cannot look "
                  "at anything else: answer from the text below. Reply in exactly this shape, nothing before it:\n"
                  "1. the most likely reason it keeps failing (one line)\n2. the next most likely (one line); an optional 3.\n"
                  "That is 2-3 ranked numbered hypotheses, then a line starting `DECISION: <word>` where word is one of retry, re-tier "
                  "(one tier stronger), split, re-spec, park, then `CAUSE: <one of: " + "; ".join(budget.CAUSES) + "> - <one line why>`, "
                  "then `CHANGE: <what is different on the next attempt>` (required for retry: an unchanged retry is refused).\n\n"
                  f"ISSUE: {common.redact(issue, 400)}\n\nATTEMPTS SO FAR:\n{attempts}\n\nTASK NOTE:\n{common.redact_block(self.note_text(t), NOTE_CAP)}\n\n"
                  f"LOG TAIL:\n{common.redact_block(tail, TAIL_CAP)}\n")
        epoch = self.s.get("command_epochs", {}).get(tid, 0)
        rc, text = self.responsive_call(self.opus.ask, prompt, common.vault_forge(self.cfg), child_env(extra_allow=self.lc.get("env_allow", ()), nvm_bin=self.nvm_bin, timeouts=False))
        if epoch != self.s.get("command_epochs", {}).get(tid, 0):
            self.s["pending_escalations"].pop(tid, None)
            return  # an explicit user command wins over the in-flight model response
        if rc != 0:
            self.write(tid, {"escalations": t["escalations"]})  # a failed call is not a decision
            n = self.s["escalation_failures"].get(tid, 0) + 1
            self.s["escalation_failures"][tid] = n
            if n >= MAX_ESCALATION_CALL_FAILURES:
                self.hard_block(t, "the Opus escalation call failed three times", issue, "diagnosis_down")
                self.s["escalation_failures"].pop(tid, None)
                return
            self.s["pending_escalations"][tid] = {"at": self.clock.now() + ESCALATION_BACKOFF[min(n - 1, 1)], "issue": issue, "tail": common.redact_block(tail, TAIL_CAP)}
            return
        self.s["escalation_failures"].pop(tid, None)
        self.apply_decision(t, parse_reply(text), issue, text)

    def apply_decision(self, t, rep, issue, text):
        """`rep` is parse_reply(): None (no DECISION line, or not 2-3 hypotheses) goes to the PO. A retry needs a stated change (written for
        the runner, which hands it to bin/build as --changed); a re-tier goes ONE step UP, counted against the budget. Every other outcome is a
        PO stop with the escalation block (one generator, budget.stop_block)."""
        tid = t["id"]
        word = rep["word"] if rep else None
        self.record(t, f"decision: {word or 'unparseable'}", issue, text)
        self.s["relaunch"] = [x for x in self.s["relaunch"] if x != tid]
        go = None
        if rep is None:
            self.po_stop(t, "unparseable", "HARD: Opus decided unparseable", rep)
        elif word == "retry":
            go = budget.stated(rep["change"])
            if not go:
                self.po_stop(t, "no_change", "HARD: Opus decided retry but stated no change", rep)
        elif word == "re-tier":
            new, code = budget.tier_up(self.project, tid, t["tier"], cfg=self.cfg)
            if code:
                self.po_stop(t, code, f"HARD: re-tier refused ({code})", rep)
            else:
                go = budget.stated(f"moved from tier {t['tier']} to tier {new}" + (f": {rep['change']}" if rep["change"] else ""))
                self.write(tid, {"tier": new})
                self.s["granted"][tid] = new
        else:
            self.po_stop(t, "decision", f"HARD: Opus decided {word}", rep, word)
        if not go:
            return
        common.write_atomic(os.path.join(self.rundir(tid), "changed"), go)
        self.write(tid, {"status": "todo", "blocked_reason": ""})
        self.s.setdefault("restart", [])
        if tid not in self.s["restart"]:
            self.s["restart"].append(tid)

    def po_stop(self, t, code, reason, rep=None, word=""):
        """Every stop that needs the PO: status blocked, needs_user, stop_reason po-decision, the block under `## Escalation` in the note, and
        printed. The cause class and its one line come from the escalation call when it gave them; otherwise the stop's own default."""
        rep = rep or {}
        block = budget.stop_block(self.project, t["id"], code, tier=t["tier"], cfg=self.cfg, cause=rep.get("cause") or None, why=rep.get("why", ""),
                                  diagnosis=(rep.get("hypotheses") or [""])[0], word=word)
        self.write(t["id"], {"status": "blocked", "needs_user": True, "stop_reason": "po-decision", "blocked_reason": reason},
                   "## Escalation", block.splitlines())
        print(block, flush=True)
        return block

    def hard_block(self, t, why, issue, code="repeat"):
        self.po_stop(t, code, f"HARD: {why}")
        self.record(t, f"hard block: {why}", issue, "")

    def note_text(self, t):
        with contextlib.suppress(OSError), open(t["path"], encoding="utf-8", errors="replace") as f:
            return f.read()
        return ""

    def record(self, t, outcome, issue, text):
        """Append one numbered block to Forge/<project>/escalations/<id>.md (guarded; the model's reply is redacted and capped)."""
        rel = f"{self.project}/escalations/{t['id']}.md"
        path = os.path.join(common.vault_forge(self.cfg), rel)
        old = open(path, "rb").read() if os.path.exists(path) else None
        n = (old or b"").decode("utf-8", "replace").count("\n## record ") + 1
        block = f"\n## record {n}\n\n- {outcome}\n- issue: {common.redact(issue, 300)}\n- at: {common.iso()}\n" + (f"\n{common.redact_block(text, 1500)}\n" if text else "")
        head = (old or b"").decode("utf-8", "replace") or f"---\ntype: escalation\ntask: {t['id']}\nproject: {self.project}\n---\n# Escalations for {t['id']}\n"
        with contextlib.suppress(vault.GuardConflict, OSError):
            vault.vault_write_guarded(self.cfg, rel, head.rstrip("\n") + "\n" + block, hashlib.sha256(old).hexdigest() if old is not None else None)

    def retry_escalations(self, tasks):
        now = self.clock.now()
        for tid, p in list(self.s["pending_escalations"].items()):
            t = tasks.get(tid)
            if t is None or t["needs_user"]:
                del self.s["pending_escalations"][tid]
            elif now >= p["at"]:
                self.escalate(t, p["issue"], p["tail"])

    # ---- data gate (D1)

    def gate_status(self, t):
        hook = self.lc.get("gate_check")
        if not hook or not t["data_gate"]:
            return None
        now = self.clock.now()
        hit = self.gate_cache.get(t["id"])
        if hit and now - hit[0] < GATE_CACHE_S:
            return hit[1]
        env = child_env(extra_allow=self.lc.get("env_allow", ()), nvm_bin=self.nvm_bin, timeouts=False)
        env.update(FORGE_PROJECT=self.project, FORGE_TASK=t["id"], FORGE_TASK_STATUS=t["status"], FORGE_DATA_GATE=str(t["data_gate"]))
        rc, out = self.gate_runner([os.path.expanduser(a) for a in hook], os.path.expanduser(self.lc.get("repo", ".")), env, GATE_TIMEOUT_S)
        res = {"status": "MISSING", "counts": {}}
        if rc == 0:
            with contextlib.suppress(ValueError, TypeError, AttributeError, IndexError):
                d = json.loads(out.strip().splitlines()[-1])
                if d.get("status") in ("PASS", "FAIL", "MISSING"):
                    counts = {str(k): v for k, v in list((d.get("counts") or {}).items())[:COUNTS_MAX] if isinstance(v, (int, float)) and not isinstance(v, bool)}
                    res = {"status": d["status"], "counts": counts}
        self.gate_cache[t["id"]] = (now, res)
        return res

    def check_gates(self, tasks):
        for t in tasks.values():
            if t["status"] != "done" or t["needs_user"] or t["id"] in self.lanes or not t["data_gate"]:
                continue
            g = self.gate_status(t)
            if g and g["status"] == "FAIL":
                self.write(t["id"], {"status": "blocked", "blocked_reason": "data gate FAIL"}, "## Gate", [f"gate FAIL counts: {json.dumps(g['counts'], sort_keys=True)}"])
                self.escalate(self.tasks()[t["id"]], "the data gate reports FAIL", f"gate FAIL counts: {json.dumps(g['counts'], sort_keys=True)}")

    def blocker_ok(self, b, tasks):
        if b.get("status") != "done":
            return False
        if b["data_gate"] and self.lc.get("gate_check"):
            g = self.gate_status(b)
            return bool(g and g["status"] == "PASS")
        return True

    # ---- checks (D4)

    def checks_argv(self):
        """`bin/checks` for this project: its repo, plus the project's own `checks_args` (for example `["--only", "config,vault-path"]`)."""
        argv = [os.path.join(self.bin, "checks"), "--project", self.project]
        if self.lc.get("repo"):
            argv += ["--repo", os.path.expanduser(self.lc["repo"])]
        return argv + [str(x) for x in self.lc.get("checks_args", [])]

    def _real_checks(self):
        return subprocess.run(self.checks_argv(), capture_output=True, stdin=subprocess.DEVNULL, timeout=900).returncode

    def maintain_checks(self):
        now = self.clock.now()
        if self.s["last_checks"] and now - self.s["last_checks"] < CHECKS_EVERY_S and not self.s["checks_failed"]:
            return
        if self.s["checks_failed"] and now - self.s["last_checks"] < 300:
            return  # a failed check is looked at again every five minutes, not every pass
        try:
            rc = self.responsive_call(self.checks_runner)
        except Exception as ex:
            common.log_error("lanes.checks", ex)
            rc = 1
        self.s["last_checks"], self.s["checks_failed"] = now, ("" if rc == 0 else "checks failed")

    # ---- recovery and launches

    def live_runner(self, tid):
        return tid in self.lanes or not lock_free(self.rundir(tid))

    def recover(self, tasks):
        for tid, t in tasks.items():
            if t["status"] != "doing" or t["needs_user"] or tid in self.lanes or tid in self.s["awaiting"] or tid in self.s["paused_tasks"]:
                continue
            if tid in self.s["relaunch"] or self.live_runner(tid) or tid in self.s["pending_escalations"]:
                continue
            if t["lane_relaunches"] >= MAX_LANE_RELAUNCHES:
                self.hard_block(t, f"the runner died {t['lane_relaunches']} times", "stranded in doing", "runner_died")
                continue
            self.write(tid, {"lane_relaunches": t["lane_relaunches"] + 1})
            if tid not in self.s["recovered"]:
                self.s["recovered"].append(tid)
            self.s["relaunch"].append(tid)
        # a Task's recovery is allowed again once it leaves `doing`
        self.s["recovered"] = [x for x in self.s["recovered"] if x in tasks and tasks[x]["status"] == "doing"]

    def clone_owners(self):
        """Saved nonterminal Tasks own their physical clone even while held."""
        if self.lc.get("workspace", "worktree") != "clones":
            return {}
        repo = os.path.expanduser(self.lc["repo"])
        prefix = os.path.basename(repo.rstrip("/")) + "-lane"
        root = os.path.realpath(os.path.expanduser(self.lc["clones_root"]))
        states = common.state_dir("runner", ledger.safe(self.project))
        owners = {}
        for tid in os.listdir(states):
            state = common.read_json(os.path.join(states, tid, "state.json"), {})
            wt = os.path.realpath(state.get("worktree") or "")
            name = os.path.basename(wt)
            if state.get("stage") in runner.TERMINAL or os.path.dirname(wt) != root or not name.startswith(prefix):
                continue
            suffix = name[len(prefix):]
            if suffix.isdigit():
                owners.setdefault(int(suffix), set()).add(tid)
        return owners

    def free_lane(self, tid=None):
        used = {r["lane"] for r in self.lanes.values()}
        owners = self.clone_owners()
        reserved = [n for n, ids in owners.items() if ids == {tid}] if tid else []
        candidates = reserved or list(range(1, self.max_lanes() + 1))
        for n in candidates:
            if n not in used and (n not in owners or owners[n] == {tid}):
                return n
        return None

    def tier_ok(self, t):
        caps = self.tier_caps()
        if self.s["granted"].get(t["id"]) == t["tier"]:  # C2: the escalation moved this Task up (PO decision), so that tier runs here, one lane
            caps.setdefault(t["tier"], 1)
        if t["tier"] not in caps:
            self.s["refusals"][t["id"]] = f"tier {t['tier']} is not allowed here (caps: {', '.join(map(str, sorted(caps)))})"
            return False
        self.s["refusals"].pop(t["id"], None)
        return sum(1 for r in self.lanes.values() if r["tier"] == t["tier"]) < caps[t["tier"]]

    def is_ready(self, t, tasks):
        if t["status"] != "todo" or t["needs_user"] or t["id"] in self.lanes or t["id"] in self.s["pending_escalations"]:
            return False
        if t["id"] in self.s["paused_tasks"] or t["id"] in self.s["awaiting"]:  # held by a pause or a gate, not waiting for a lane
            return False
        return all(b in tasks and self.blocker_ok(tasks[b], tasks) for b in t["blocked_by"])

    def launch(self, tasks):
        if self.s["checks_failed"]:
            return
        queue = [tid for tid in self.s["relaunch"] if tid in tasks]
        self.s["relaunch"] = []
        for tid in list(self.s.get("limited", [])):
            queue.append(tid)
        self.s["limited"] = []
        for tid in queue:
            t = tasks[tid]
            if t["status"] != "done" and t["id"] not in self.lanes and not t["needs_user"] and not self.start(t):  # a gate answer relaunches a blocked Task
                self.s["relaunch"].append(tid)  # no free lane or tier slot yet: keep its place
        for tid in sorted(tasks):
            t = tasks[tid]
            if self.is_ready(t, tasks) and self.free_lane(tid) is not None and self.tier_ok(t):  # the Task's own reserved clone lane counts as free for it
                self.start(t, fresh=True)

    def start(self, t, fresh=False):
        lane = self.free_lane(t["id"])
        if lane is None or not self.tier_ok(t):
            return False
        tid, rd = t["id"], self.rundir(t["id"])
        if not lock_free(rd):
            return True  # a runner already has it
        restart = tid in self.s.get("restart", [])
        if restart:
            self.s["restart"].remove(tid)
        try:
            argv = self.runner_argv(t, lane, restart)
        except ValueError as ex:
            self.s["refusals"][tid] = str(ex)
            return True
        env = child_env(extra_allow=self.lc.get("env_allow", ()), nvm_bin=self.nvm_bin)
        rid = reap.new_run_id()
        # The lane's run id goes in the parent chain only. The runner process must carry no FORGE_RUN_ID and no owner pid: an owner is a process
        # that must stay alive, and a runner tied to this scheduler would look orphaned the moment the scheduler restarts, and the sweep every
        # bin/build starts with (`reap --kill`) would SIGTERM it. Its children are marked by the runner itself, with the runner as owner.
        for k in ("FORGE_RUN_ID", "FORGE_OWNER_PID"):
            env.pop(k, None)
        env["FORGE_RUN_PARENTS"] = ":".join(x for x in (env.get("FORGE_RUN_PARENTS"), rid) if x)
        try:
            h = self.launcher.start(argv, env, self.lc.get("repo") and os.path.expanduser(self.lc["repo"]) or None, os.path.join(self.dir, f"{tid}.log"))
        except OSError as ex:  # the runner cannot be started (not executable, repo folder gone): say so, do not take the whole pass down
            self.s["refusals"][tid] = f"cannot start the runner: {type(ex).__name__}: {common.redact(ex, 120)}"
            return True
        self.lanes[tid] = {"lane": lane, "handle": h, "started": self.clock.now(), "tier": t["tier"], "run_id": rid}
        self.s["adopt"][tid] = {"pid": h.pid, "lane": lane, "started": self.clock.now(), "tier": t["tier"], "run_id": rid}
        return True

    def runner_argv(self, t, lane, restart=False):
        tid, rd = t["id"], self.rundir(t["id"])
        state = os.path.join(rd, "state.json")
        stage = None
        with contextlib.suppress(OSError, ValueError, TypeError):
            stage = runner.load_state(rd).stage
        base = [os.path.join(self.bin, "runner")]
        if stage and stage not in runner.TERMINAL and not restart:
            return [*base, "resume", "--project", self.project, "--task", tid]
        wt, branch = self.workspace.prepare(t, lane)
        check = t["fm"].get("check") or self.lc.get("check") or (self.cfg.get("projects", {}).get(self.project, {}) or {}).get("test_cmd")
        if not check:
            raise ValueError("no check command: set `check` in the Task note, [lanes.<project>].check or [projects.<project>].test_cmd")
        argv = [*base, "run", "--worktree", wt, "--project", self.project, "--task", tid, "--check", str(check), "--tier", str(t["tier"]),
                "--base", self.lc.get("base", "main")]
        if os.path.exists(state):
            argv.append("--restart")
        return argv

    # ---- lane states, status file

    def idle_reason(self, tasks):
        if self.draining:
            return "drained"
        if self.stopped:
            return "stopped"
        if self.s["checks_failed"]:
            return "checks_failed"
        if self.paused:
            return "usage_limit"
        todo = [t for t in tasks.values() if t["status"] == "todo" and not t["needs_user"]]
        if any(self.is_ready(t, tasks) for t in todo):
            return "slot"
        if todo:
            return "blocker"
        if self.s["awaiting"] or any(t["needs_user"] for t in tasks.values()):
            return "needs_user"
        if self.s["paused_tasks"]:
            return "paused"
        return "idle"

    def emit_lane_states(self, tasks):
        by_lane = {r["lane"]: tid for tid, r in self.lanes.items()}
        reason = self.idle_reason(tasks)
        for n in range(1, self.max_lanes() + 1):
            state = ("busy", by_lane[n], None) if n in by_lane else ("idle", None, reason)
            if self.lane_states.get(n) != state:
                self.lane_states[n] = state
                attrs = {"lane": n, "status": state[0]}
                if state[1]:
                    attrs["task_id"] = state[1]
                if state[2]:
                    attrs["reason"] = attrs["forge.reason"] = state[2]
                self.point("lane.state", attrs)

    def write_status(self, tasks, force=False):
        """Write the status note when it changed, or when `force` (every five minutes). True if written."""
        lines = [f"lanes busy: {len(self.lanes)}/{self.max_lanes()}"]
        if self.stopped:
            lines.append("stopped: draining")
        if self.paused:
            lines.append(f"paused until: {int(self.s['paused_until'])}")
        if self.s["checks_failed"]:
            lines.append("checks failed: no new launches")
        budget = 2  # chore calls per pass: a slow local model must not stall the scheduler
        for tid, r in sorted(self.lanes.items(), key=lambda kv: kv[1]["lane"]):
            lines.append(f"lane{r['lane']}: {tid} (tier {r['tier']}) running")
            now = self.now_line(tid, r, tasks.get(tid) or {}, force)
            if now:
                lines.append(f"now {tid}: {now}")
            line, budget = self.status_line(tid, budget)
            if line:
                lines.append(f"status {tid}: {line}")
        lines += [f"refused: {tid}: {why}" for tid, why in sorted(self.s["refusals"].items())]
        lines += [f"held: {tid}: waiting to ask Opus again" for tid in sorted(self.s["pending_escalations"])]
        lines += [f"gate: {tid} waits for you" for tid in sorted(self.s["awaiting"])]
        need = [t for t in tasks.values() if t["needs_user"]]
        if need:
            lines += ["", "## Needs you"] + [f"- {t['id']}: {common.redact(t['fm'].get('blocked_reason', ''), 200)}" for t in need]
        text = "\n".join(lines) + "\n"
        if text == getattr(self, "_status_text", None) and not force:
            return False
        self._status_text = text
        common.vault_write(self.cfg, self.status_rel, text)
        return True

    def now_line(self, tid, lane, task, force):
        """C3: the standup line for a running Task (budget.now_line). Made again when its ledger changes or on a forced write, never every tick, so the
        elapsed minutes do not rewrite the status note each minute. Fail-open: "" when it cannot be made."""
        try:
            st = os.stat(ledger.path(self.project, tid))
            key = (st.st_mtime_ns, st.st_size, bool(task.get("needs_user")))
        except OSError:
            key = None
        have = self.now_lines.get(tid)
        if have and have[0] == key and not force:
            return have[1]
        line = budget.now_line(self.project, tid, cfg=self.cfg, tier=lane.get("tier"), stage=(task.get("fm") or {}).get("stage"),
                               needs_user=bool(task.get("needs_user")))
        self.now_lines[tid] = (key, line)
        return line

    def status_line(self, tid, budget):
        """(one line about a running Task, remaining chore budget). The line is made once per (stage, fix round) and kept."""
        stage, rounds = None, 0
        with contextlib.suppress(OSError, ValueError, TypeError):
            st = runner.load_state(self.rundir(tid))
            stage, rounds = st.stage, st.fix_round
        if not stage:
            return "", budget
        from . import uispool
        spans = uispool.spool_tasks(self.project).get(tid, {}).get("spans", {}).values()
        watched = [s for s in spans if s.get("end") is None and s.get("attrs", {}).get("forge.hb")]
        stale = any(uispool.is_stale(s, self.clock.now()) for s in watched)
        age = max((self.clock.now() - s["hb"] for s in watched), default=None)
        key = [stage, rounds, stale]
        have = self.status_lines.get(tid)
        if have and have[0] == key:
            return have[1], budget
        if budget <= 0:
            return lanechores.template(tid, stage, rounds, stale=stale), budget
        line, _ = lanechores.status_line(tid, stage, rounds, self.cfg, self.project, stale=stale, hb_age_s=age)
        self.status_lines[tid] = (key, line)
        return line, budget - 1

    def active(self):
        return bool(self.lanes)
