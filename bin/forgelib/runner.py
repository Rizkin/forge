"""Task runner: the Task pipeline as a saved-state machine. Standard library only.

Each node runs one subprocess (bin/build, bin/review, the check command, claude -p, gh) and the next node comes from exit codes and
parsed JSON only; no model decides the sequence. State is saved at every node boundary and around every subprocess, so a runner
killed at any point resumes at the node that was running.

Two ways to build a State:
  * with `orch` (the merged orchestration, see orchestration.load): the node ids, order and per-node config come from it, its digest
    is saved, and a resume uses the saved copy even if the vault note changed. Task-note writes, the PR/CI/Merge nodes, pause and
    AwaitingGate are on. This is what bin/runner and bin/lanes use.
  * without it: today's six nodes (Preflight, Build, Check, Review, Fix, Verify) ending at Ready, no note writes. Kept so the
    runner stays usable as a library and its tests stay as they were.

Stages: a node id, or Ready / Stopped (end), Paused / AwaitingGate (held; `held_at` is where a release continues).
"""
import contextlib, fcntl, json, os, re, shlex, signal, subprocess, time
from dataclasses import asdict, dataclass, field

from . import budget, common, events, findings, ledger, obs, orchestration, reap, rights, tasknote
from .runner_nodes import NodesMixin

BIN = os.path.join(common.FORGE, "bin")
TERMINAL = ("Ready", "Stopped")
HELD = ("Paused", "AwaitingGate")
LEGACY = [{"id": n, "kind": n} for n in ("Preflight", "Build", "Check", "Review", "Fix", "Verify")]
NODE_OUTCOME = {"skipped_green": "skipped", "clean": "pass", "PASS": "pass", "PASS+NOTES": "pass", "FAIL": "fail", "fix_required": "fail",
                "fix_required_at_cap": "fail", "green": "pass", "red": "pass"}
BUILD_EXIT = {0: "pass", 1: "fail", 75: "infra", 76: "incomplete", rights.EXIT: "change_request", 124: "timeout"}
# A check that cannot run is infrastructure, not a red test. Only the test tool itself missing counts: a missing module the
# Task is about to write (ModuleNotFoundError: No module named 'calc') is a legitimate red.
CHECK_BROKEN = re.compile(r"command not found|No module named '?pytest", re.I)
DIFF_CAP, BRIEF_CAP, TAIL_CAP = 150_000, 20_000, 6_000
FAMILY = re.compile(r"^builder_family: (\w+)", re.M)
GATE = re.compile(r"^fix_required: (true|false)\b", re.M)


class Busy(Exception):
    """Another runner holds this Task's lock."""


@dataclass
class Tools:
    """argv prefixes of the programs the runner calls; tests substitute fakes."""
    build: list = field(default_factory=lambda: [os.path.join(BIN, "build")])
    review: list = field(default_factory=lambda: [os.path.join(BIN, "review")])
    claude: list = field(default_factory=lambda: ["claude"])
    ralph: list = field(default_factory=lambda: [os.path.join(BIN, "ralph")])
    skills: list = field(default_factory=lambda: [os.path.join(BIN, "skills")])
    gh: list = field(default_factory=lambda: ["gh"])
    watch_pr: list = field(default_factory=lambda: shlex.split(os.environ["FORGE_WATCH_PR_CMD"]) if os.environ.get("FORGE_WATCH_PR_CMD")
                           else [os.path.join(BIN, "watch-pr", "watch-pr")])  # FORGE_WATCH_PR_CMD: a stand-in for proofs and tests only
    ci_gate: list = field(default_factory=lambda: [os.path.join(BIN, "ci-gate")])
    telemetry: list | None = None  # [bin/telemetry] when bin/runner drives a real Task; None in tests (it re-renders the real vault)


@dataclass
class State:
    task: str
    project: str
    worktree: str
    base: str
    base_sha: str
    brief: str
    check: str
    tier: int
    tool: str | None = None
    model: str | None = None
    scope: str | None = None
    max_turns: int | None = None
    review_n: int | None = None
    verify_model: str = "opus"
    max_fix: int = 3
    stage: str = "Preflight"  # the node to run next, or the node in flight when the runner died
    attempt: int = 0  # times the current stage has been started (2 after a resume)
    fix_round: int = 0
    reviews: int = 0
    builder_family: str = ""
    build_outcome: str | None = None
    check_ok: bool | None = None
    review_gate: str | None = None
    prior_findings: str | None = None  # findings.json of the last review, for the delta re-review
    head_before_fix: str | None = None
    pending_fix: str | None = None  # prompt file for the Fix node
    pending_changed: str | None = None  # what this fix round changes (C2): bin/build refuses a fix with no stated change
    leftovers: int = 0  # review findings that did not need a fix (Follow-ups in the Task note)
    verify_verdict: str | None = None
    verify_notes: list = field(default_factory=list)
    ready_sha: str | None = None
    stop_reason: str | None = None
    child_pgid: int | None = None  # process group of the subprocess in flight, for orphan cleanup
    child_start: int | None = None
    history: list = field(default_factory=list)  # [stage, outcome, seconds]
    # slice 2
    orch: dict | None = None  # the merged orchestration this run started with
    orch_digest: str = ""
    spike: bool = False
    held_at: str | None = None  # where a Paused or AwaitingGate run continues
    gate: dict | None = None  # {"gate", "node", "summary", "on_approve", "reset", "decision"}
    retried_incomplete: bool = False
    branch: str = ""
    repo: str = ""  # owner/name, from the PR url
    pr_number: int = 0
    pr_url: str = ""
    g3_sha: str | None = None
    verified_sha: str | None = None  # the head the verifier passed; Merge refuses any other
    ci_tries: int = 0
    baseline_failed: bool = False  # the check's failures are all ones the base commit has too (D6)
    baseline_ids: list | None = None  # failing test ids on the base commit, found once on the first red check
    telemetry_started: bool = False  # `bin/telemetry start` is called once per Task run, at the first builder node


def run_dir(project, task):
    return common.state_dir("runner", ledger.safe(project), ledger.safe(task))


def lock_path(rundir):
    # The lock inode must survive deletion/recreation of this Task's run folder.
    parent = os.path.join(os.path.dirname(rundir), ".locks")
    os.makedirs(parent, mode=0o700, exist_ok=True)
    return os.path.join(parent, os.path.basename(rundir) + ".lock")


def load_state(rundir):
    with open(os.path.join(rundir, "state.json")) as f:
        return State(**json.load(f))


def gate_path(project, task, node):
    return os.path.join(common.state_dir("gates", ledger.safe(project)), f"{ledger.safe(task)}-{ledger.safe(node)}.json")


def decide(rundir, decision):
    """Record the user's answer to the gate a Task is waiting at; the next `run` acts on it. False if it is not waiting at one."""
    if decision not in ("approve", "reject"):
        raise ValueError("decision must be approve or reject")
    fd = acquire(lock_path(rundir))
    try:
        try:
            st = load_state(rundir)
        except (OSError, ValueError, TypeError):
            return False
        if st.stage != "AwaitingGate" or not st.gate:
            return False
        st.gate["decision"] = decision
        common.write_atomic(os.path.join(rundir, "state.json"), json.dumps(asdict(st), indent=1))
        return True
    finally:
        os.close(fd)


def _starttime(pid):
    try:
        with open(f"/proc/{pid}/stat") as f:
            return int(f.read().rsplit(")", 1)[1].split()[19])
    except (OSError, IndexError, ValueError):
        return None


def reap_orphan(st):
    """A killed runner leaves its subprocess tree running. Kill that process group before the node runs again.
    A pid that is now an unrelated group leader (same number, different start time) is left alone."""
    pg = st.child_pgid
    if not pg:
        return False
    try:
        os.killpg(pg, 0)
    except ProcessLookupError:
        return False
    cur = _starttime(pg)
    if cur is not None and cur != st.child_start:
        return False
    with contextlib.suppress(ProcessLookupError):
        os.killpg(pg, signal.SIGKILL)
    for _ in range(50):
        try:
            os.killpg(pg, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    return True


def acquire(path):
    """Exclusive lock for one Task's runner. The kernel drops it when the process dies, so kill -9 leaves no stale lock."""
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        raise Busy(path)
    return fd


class Trace:
    """Spans as JSON lines in the Task's run dir. A start line is written when a span opens, so a killed node still leaves a trace.
    Only these attributes are ever written: never prompts, diffs, test output, file contents or paths."""
    ALLOWED = ("task", "node", "binary", "exit_code", "seconds", "attempt", "fix_round", "outcome")

    def __init__(self, path, task):
        self.path, self.task, self.stack, self.n = path, task, [], 0

    def _write(self, rec):
        with open(self.path, "a") as f:
            f.write(json.dumps(rec) + "\n")

    @contextlib.contextmanager
    def span(self, name, **attrs):
        self.n += 1
        sid, parent = f"{os.getpid()}-{self.n}", self.stack[-1] if self.stack else None
        self.stack.append(sid)
        t0 = time.time()
        self._write({"ev": "start", "name": name, "span": sid, "parent": parent, "t": t0})
        out = dict(attrs)
        try:
            yield out
        finally:
            self.stack.pop()
            keep = {k: v for k, v in {"task": self.task, **out}.items() if k in self.ALLOWED}
            self._write({"ev": "end", "name": name, "span": sid, "parent": parent, "t": time.time(), "attrs": keep})


@dataclass
class Cli:
    code: int
    seconds: float
    out: str
    err_path: str


def child_env(extra=None):
    """The caller's env plus the dirs a non-login shell lacks: ~/.local/bin (claude) and the nvm bin dir (codex, opencode).
    bin/review drops a reviewer whose binary is not on PATH without saying so."""
    env = dict(os.environ, **(extra or {}))
    add = [os.path.expanduser("~/.local/bin")]
    try:
        add.append(common.load_cfg()["roles"]["build"]["tier3"].get("opencode_path_dir", ""))
    except Exception:
        pass
    have = env.get("PATH", "").split(os.pathsep)
    env["PATH"] = os.pathsep.join([d for d in add if d and os.path.isdir(d) and d not in have] + have)
    return env


class Runner(NodesMixin):
    def __init__(self, st, rundir, tools=None, cfg=None):
        self.st, self.dir, self.tools, self.cfg = st, rundir, tools or Tools(), cfg
        self.path = os.path.join(rundir, "state.json")
        self.pause_path = os.path.join(rundir, "pause")
        self.trace = Trace(os.path.join(rundir, "trace.jsonl"), st.task)
        self.run_id, self.ev, self.cur = reap.new_run_id(), None, None
        self.marker = {k: v for k, v in reap.mark(dict(os.environ), self.run_id).items() if k in ("FORGE_RUN_ID", "FORGE_OWNER_PID", "FORGE_RUN_PARENTS")}

    # the pipeline

    @property
    def nodes(self):
        return self.st.orch["nodes"] if self.st.orch else LEGACY

    def node(self, nid):
        return next((n for n in self.nodes if n["id"] == nid), None)

    def applies(self, n):
        w, st = n.get("when") or "always", self.st
        return not ((w == "tier_4" and st.tier != 4) or (w == "not_tier_4" and st.tier == 4) or (w == "not_spike" and st.spike))

    def nxt(self, cur):
        """The node after `cur` whose `when` applies, else Ready. Fix is never next: it is reached only by a failed check, review or verify."""
        ids = [n["id"] for n in self.nodes]
        for n in self.nodes[ids.index(cur) + 1:] if cur in ids else []:
            if self.applies(n) and n["kind"] != "Fix":
                return n["id"]
        return "Ready"

    def to(self, kind):
        """The first node of this kind that applies (the real Check, not the preflight one), or None."""
        for n in self.nodes:
            if n["kind"] == kind and n.get("on_fail") != "stop" and self.applies(n):
                return n["id"]
        return None

    def resolve(self, target, cur):
        if target in TERMINAL or target in HELD:
            return target
        if target == "NEXT":
            return self.nxt(cur)
        if self.node(target):
            return target
        got = self.to(target)
        if got is None:
            self.st.stop_reason = f"the pipeline has no {target} node"
            return "Stopped"
        return got

    def agent_cfg(self):
        """The current node's `agent` block and max_turns for this tier (orchestration runs only)."""
        n, st = self.cur or {}, self.st
        mt = n.get("max_turns")
        if isinstance(mt, dict):
            mt = mt.get(str(st.tier), mt.get("default"))
        tool = (n.get("agent") or {}).get("tool_by_tier", {}).get(str(st.tier))
        return mt, tool

    # state and process plumbing

    def save(self):
        common.write_atomic(self.path, json.dumps(asdict(self.st), indent=1))

    def note(self, fields=None, section=None, lines=None):
        """Write the Task note through the hash guard (orchestration runs with a vault only). NoteConflict stops the run."""
        if not (self.cfg and self.st.orch):
            return
        try:
            tasknote.update(self.cfg, self.st.project, self.st.task, fields, section, lines)
        except tasknote.NoteConflict:
            raise
        except Exception as ex:  # a vault that is down must not kill the run
            common.log_error("runner.note", ex)

    def _release(self):
        """A held run continues when its hold is lifted: the pause flag is gone, or a gate decision has arrived."""
        st = self.st
        if st.stage == "Paused" and not os.path.exists(self.pause_path):
            st.stage, st.held_at = st.held_at or "Preflight", None
        elif st.stage == "AwaitingGate" and st.gate and st.gate.get("decision"):
            g, st.gate = st.gate, None
            with contextlib.suppress(OSError):
                os.remove(gate_path(st.project, st.task, g["node"]))
            if g["decision"] == "approve":
                for k, v in (g.get("reset") or {}).items():
                    setattr(st, k, v)
                st.stage, st.held_at = g["on_approve"], None
                with contextlib.suppress(tasknote.NoteConflict):
                    self.note({"status": "doing", "blocked_reason": ""})
            else:
                st.stop_reason = f"rejected at gate {g['gate']}"
                st.stage = "Stopped"
        self.save()

    def run(self, lock_fd=None):
        """Run until the Task ends ("Ready" or "Stopped") or is held ("Paused", "AwaitingGate"); return the stage.
        Raises Busy if another runner holds the Task."""
        fd = acquire(lock_path(self.dir)) if lock_fd is None else lock_fd
        try:
            self._release()
            while self.st.stage not in TERMINAL and self.st.stage not in HELD:
                if self.st.orch and os.path.exists(self.pause_path):
                    self.st.held_at, self.st.stage = self.st.stage, "Paused"
                    self.save()
                    break
                self._step()
        finally:
            if lock_fd is None:
                os.close(fd)
            reap.reap_run(self.run_id, "run_end", self.st.project, self.st.task)
            obs.ship_detached()
        return self.st.stage

    def _step(self):
        st, name = self.st, self.st.stage
        self.cur = self.node(name)
        if self.cur is None:
            st.stop_reason, st.stage = f"unknown node {name!r} in the saved pipeline", "Stopped"
            self.save()
            return
        if reap_orphan(st):
            print(f"[{name}] killed an orphaned subprocess left by the previous runner")
        st.attempt += 1
        self.save()
        t0 = time.monotonic()
        ev_attrs = {"stage": name, "attempt": st.attempt, "fix_round": st.fix_round}
        try:
            with events.span(f"node.{name}", st.project, st.task, ev_attrs) as ev, \
                    self.trace.span("forge.task.step", node=name, attempt=st.attempt, fix_round=st.fix_round) as sp:
                self.ev = ev
                self.enter(self.cur)
                outcome, nxt = getattr(self, "node_" + self.cur["kind"])()
                secs = time.monotonic() - t0
                sp.update(seconds=round(secs, 2), outcome=outcome)
                if NODE_OUTCOME.get(outcome, outcome) in events.OUTCOMES:
                    ev.set(outcome=NODE_OUTCOME.get(outcome, outcome))
        except tasknote.NoteConflict:
            secs, outcome = time.monotonic() - t0, "stopped"
            st.stop_reason, nxt = "note_conflict", "Stopped"
        nxt = self.resolve(nxt, name)
        st.history.append([name, outcome, round(secs, 2)])
        st.stage, st.attempt, st.child_pgid, st.child_start = nxt, 0, None, None
        if nxt == "Stopped" and st.stop_reason != "note_conflict":
            with contextlib.suppress(tasknote.NoteConflict):
                self.note({"status": "blocked", "blocked_reason": st.stop_reason or "stopped"})
        self.save()
        print(f"[{name}] {outcome} -> {nxt}")

    def enter(self, node):
        """Task-note writes at a node's start: doing and stage 4 at the first builder, stage 5 at Review."""
        k = node["kind"]
        if k in ("Build", "Ralph"):
            self.note({"status": "doing", "stage": 4})
            if not self.st.telemetry_started:
                self.st.telemetry_started = True
                self.telem("start", "--tier", str(self.st.tier))
        elif k == "Review":
            self.note({"stage": 5})
            self.telem("phase", "--phase", "review")

    def cli(self, name, argv, *, timeout, stdin_text=None, extra_env=None, env=None):
        st = self.st
        logs = os.path.join(self.dir, "logs")
        os.makedirs(logs, exist_ok=True)
        stem = os.path.join(logs, f"{st.stage}-{st.attempt}-{name}")
        with self.trace.span("forge.agent.cli", binary=name, attempt=st.attempt) as sp, open(stem + ".err", "w") as err:
            t0 = time.monotonic()
            try:
                p = subprocess.Popen(argv, cwd=st.worktree, env={**(env or child_env(extra_env)), **self.marker, **(self.ev.env() if self.ev else {})}, stdout=subprocess.PIPE, stderr=err,
                                     stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL, text=True,
                                     start_new_session=True)
            except OSError as ex:  # program missing or not executable
                err.write(f"{type(ex).__name__}: {ex}\n")
                sp.update(exit_code=127, seconds=0.0)
                return Cli(127, 0.0, "", stem + ".err")
            st.child_pgid, st.child_start = p.pid, _starttime(p.pid)
            self.save()
            try:
                out, _ = p.communicate(stdin_text, timeout=timeout)
                code = p.returncode
            except subprocess.TimeoutExpired:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(p.pid, signal.SIGKILL)
                out, _ = p.communicate()
                code = 124
            secs = time.monotonic() - t0
            sp.update(exit_code=code, seconds=round(secs, 2))
        with open(stem + ".out", "w") as f:
            f.write(out or "")
        return Cli(code, secs, out or "", stem + ".err")

    def stop(self, reason):
        self.st.stop_reason = reason
        return "stopped", "Stopped"

    def git(self, *args):
        return common.sh(["git", "-C", self.st.worktree, *args])[1].strip()

    def fix_used(self):
        """Fix rounds spent on this Task. bin/build counts them in the usage ledger and refuses past the cap, and the ledger outlives a
        restarted run, so an orchestration run counts the larger of its own count and the ledger's."""
        st = self.st
        if not st.orch:
            return st.fix_round
        try:
            logged = ledger.next_attempt("fix", "builder", st.project, st.task) - 1
        except Exception:
            logged = 0
        return max(st.fix_round, logged)

    def dirty(self):
        """Uncommitted changes that are not interpreter droppings (a test run leaves __pycache__ and .pyc files behind)."""
        out = common.sh(["git", "-C", self.st.worktree, "status", "--porcelain", "--untracked-files=all"])[1]
        return [x for x in out.splitlines() if x.strip() and "__pycache__" not in x and not x.endswith(".pyc")]

    def run_check(self):
        return self.cli("check", ["bash", "-lc", self.st.check], timeout=1800)

    @staticmethod
    def check_broken(r):
        with open(r.err_path) as f:
            return r.code in (126, 127) or bool(CHECK_BROKEN.search(r.out + f.read()))

    def brief_text(self):
        with open(self.st.brief) as f:
            return f.read()

    def write_fix_prompt(self, lines, source="problems"):
        st = self.st
        first = next((x.strip("- ").strip() for x in lines if x.strip("- ").strip() and not x.startswith("The tests fail")), "")
        st.pending_changed = f"fix round {st.fix_round + 1}: prompt now carries the {source}" + (f" ({first[:50]})" if first else "")
        path = os.path.join(self.dir, f"fix-{st.fix_round + 1}.md")
        with open(path, "w") as f:
            f.write(f"Task {st.task}, fix round {st.fix_round + 1}.\n\nFix only the problems listed below. Change as little as possible. "
                    f"Run `{st.check}` until it passes, then commit.\n\nPROBLEMS:\n" + "\n".join(lines) +
                    f"\n\nThe original brief, for context only:\n\n{self.brief_text()}\n")
        st.pending_fix = path

    def take_changed(self):
        """A statement the escalation call left in <rundir>/changed (a retry decision); read once, then removed."""
        path = os.path.join(self.dir, "changed")
        try:
            with open(path) as f:
                text = f.read().strip()
            os.unlink(path)
            return text or None
        except OSError:
            return None

    def run_builder(self, prompt_file, phase, max_turns=None, tier=None, changed=None):
        st = self.st
        with contextlib.suppress(OSError, ValueError):  # the scheduler's `tier` command drops the new tier here; it applies from this builder run
            with open(os.path.join(self.dir, "tier")) as f:
                st.tier = int(f.read().strip())
        mt, tool = self.agent_cfg() if st.orch else (None, None)
        argv = [*self.tools.build, "--tier", str(tier or st.tier), "--worktree", st.worktree, "--prompt-file", prompt_file,
                "--check", st.check, "--project", st.project, "--task", st.task, "--phase", phase]
        changed = changed or self.take_changed() or (st.pending_changed if phase == "fix" else None)  # a scheduler statement is newer than the round's
        for flag, val in (("--changed", changed), ("--tool", st.tool or tool), ("--model", st.model), ("--scope", st.scope),
                          ("--max-turns", max_turns or st.max_turns or mt)):
            if val:
                argv += [flag, str(val)]
        r = self.cli("build", argv, timeout=3600)
        with open(r.err_path) as f:
            err = f.read()
        m = FAMILY.search(err)
        if m:
            st.builder_family = m.group(1)
        st.build_outcome = BUILD_EXIT.get(r.code, f"exit{r.code}")
        for l in err.splitlines():  # C3: the standup line bin/build prints at 50% and 100% of a budget goes to the lane log (this run's stdout)
            if l.startswith(budget.STANDUP):
                print(common.redact(l, 400), flush=True)
        if budget.MARK in err:  # bin/build refused on the failure budget and wrote the stop into the Task note (budget.halt)
            first = (budget.from_stderr(err).splitlines() or [budget.MARK])[0]
            return self.hard_stop(first) if st.orch else self.stop(first)
        if budget.CHANGE_MARK in err:  # bin/build refused a retry that states no (or a repeated) change
            first = next((l for l in err.splitlines() if budget.CHANGE_MARK in l), budget.CHANGE_MARK)
            return self.hard_stop(first) if st.orch else self.stop(first)
        if "fix-round cap" in err:
            if st.orch:  # the cap is spent: no more Fix, the verifier judges the head, and the user decides
                return self.hard_stop("the fix-round cap is spent (bin/build refused another fix round)", on_approve=self.to("Verify") or self.cur["id"])
            return self.stop("bin/build refused: fix-round cap")
        if r.code == 75:
            return self.stop("builder infrastructure failure (quota, auth or hung); see logs, then `bin/runner resume`")
        if r.code == rights.EXIT:
            req = rights.from_stderr(err) or "see the builder's log"
            return self.hard_stop(f"change request from the builder (past the G2 commitment boundary): {req}")
        return st.build_outcome, "Check"

    # nodes: each returns (outcome, next). `next` is a node id, a node kind, "NEXT" (the following node), or Ready / Stopped / a held stage.

    def node_Preflight(self):
        """Run the check once before any builder spend: a check that cannot run would burn every fix round."""
        st = self.st
        if not os.path.isdir(st.worktree) or not self.git("rev-parse", "HEAD"):
            return self.stop(f"worktree {st.worktree} is not a git checkout")
        r = self.run_check()
        if self.check_broken(r):
            return self.stop(f"the check command cannot run (exit {r.code}); fix it before building")
        return ("green" if r.code == 0 else "red"), "NEXT"

    def node_Build(self):
        st = self.st
        r = self.run_check()
        worked = bool(self.work_files()) if st.orch else self.git("rev-parse", "HEAD") != st.base_sha
        if r.code == 0 and worked:  # safe to run twice: the work is already there
            if self.dirty():
                return self.stop("the check is green but the worktree has uncommitted changes; commit them, then `bin/runner resume`")
            st.build_outcome = "skipped_green"
            return "skipped_green", "Check"
        return self.not_empty(*self.build_with_retry(st.brief, "build"))

    def node_Check(self):
        st = self.st
        if (self.cur or {}).get("on_fail") == "stop":  # the orchestration's preflight
            return self.node_Preflight()
        r = self.run_check()
        st.check_ok = r.code == 0
        if st.check_ok:
            return "pass", "NEXT"
        if self.check_broken(r):
            return self.stop(f"the check command cannot run (exit {r.code}); not spending a fix round on it")
        if st.orch and self.only_baseline_failures(r):
            st.check_ok = True
            return "baseline", "NEXT"
        if self.fix_used() >= st.max_fix:
            return self.hard_stop(f"tests still failing after {st.max_fix} fix rounds", on_approve=self.to("Verify") or self.cur["id"])
        tail = "\n".join(common.redact(line) for line in r.out.splitlines()[-80:])
        self.write_fix_prompt(["The tests fail. Output tail:", tail], "failing check output")
        return "fail", "Fix"

    def node_Review(self):
        st = self.st
        if st.orch and self.empty_change():
            return self.stop("empty diff: nothing to review")
        out = os.path.join(self.dir, f"review-{st.reviews + 1}")
        argv = [*self.tools.review, "--base", st.base, "--out", out, "--project", st.project, "--task", st.task]
        if st.builder_family:
            argv += ["--builder", st.builder_family]
        n_rev = st.review_n or (self.cur or {}).get("max_reviewers")  # the orchestration's max_reviewers when the caller gave none
        if n_rev:
            argv += ["--n", str(n_rev)]
        fams = (self.cur or {}).get("reviewers")
        if st.orch and fams:  # the node's reviewer families, in priority order
            argv += ["--families", ",".join(fams)]
        gate_at = (self.cur or {}).get("severity_gate", "major") if st.orch else "major"
        if gate_at != "major":
            argv += ["--severity-gate", gate_at]
        if st.prior_findings and st.head_before_fix:  # re-review of a fix: only the fix diff, against the earlier findings
            argv += ["--since", st.head_before_fix, "--prior", st.prior_findings]
        r = self.cli("review", argv, timeout=1800)
        m = GATE.search(r.out.strip().splitlines()[-1]) if r.out.strip() else None
        if r.code != 0 or not m:
            return self.stop(f"review failed (exit {r.code}); see logs")
        st.reviews += 1
        st.review_gate = r.out.strip().splitlines()[-1]
        st.prior_findings = os.path.join(out, "findings.json")
        data = common.read_json(st.prior_findings, {})
        found = data.get("findings", [])
        blocking = [x for x in found if findings.needs_fix(x, gate_at)]
        st.leftovers = len(found) - len(blocking) + len(data.get("deferred", []))
        rest = [x for x in found if x not in blocking]
        if rest:
            self.note(section="## Follow-ups", lines=[f"- [{x.get('severity', '?')}] {x.get('file', '?')}:{x.get('line', '?')} {common.redact(x.get('claim', ''), 200)}"
                                                      for x in rest])
        if m.group(1) == "false":
            return "clean", "NEXT"
        if self.fix_used() >= st.max_fix:  # at the cap rebuild nothing: the verifier judges the current head
            return "fix_required_at_cap", "NEXT"
        self.write_fix_prompt([f"- [{x['severity']}] {x['file']}:{x['line']} {x['claim']} (evidence: {x['evidence'] or 'none'})"
                               for x in blocking], "review findings")
        return "fix_required", "Fix"

    def node_Fix(self):
        st = self.st
        st.head_before_fix = self.git("rev-parse", "HEAD")
        outcome, nxt = self.build_with_retry(st.pending_fix, "fix")
        if st.orch and nxt == "Check" and self.git("rev-parse", "HEAD") == st.head_before_fix and not self.dirty():
            return self.stop("empty fix: the fix round changed nothing")
        if nxt == "Check":
            st.fix_round += 1
            return outcome, (self.cur or {}).get("loop_to") or "Check"
        return outcome, nxt

    def node_Verify(self):
        if self.st.orch:
            return self.verify_with_tools()
        return self.verify_legacy()

    def verify_legacy(self):
        st = self.st
        if st.verify_model == "none":
            return self.ready("skipped")
        try:
            diff, _ = common.get_diff(st.base, cwd=st.worktree)
        except subprocess.CalledProcessError:
            return self.stop(f"cannot diff {st.base}...HEAD in the worktree")
        if common.scan(diff):
            return self.stop("possible secrets on added diff lines; not sending the diff to the verifier")
        tests = self.run_check()
        note = " (truncated)" if len(diff) > DIFF_CAP else ""
        prompt = ("You are an independent verifier, not the author. Judge whether the change meets the Task's acceptance criteria, "
                  "using the brief, the diff and the test output below. PASS: criteria met. PASS+NOTES: met, with non-blocking notes. "
                  "FAIL: a criterion is not met or a test fails.\n"
                  'Reply with JSON only: {"verdict": "PASS" or "PASS+NOTES" or "FAIL", "reasons": ["..."]}\n\n'
                  f"BRIEF:\n{self.brief_text()[:BRIEF_CAP]}\n\nDIFF{note}:\n{diff[:DIFF_CAP]}\n\nTEST OUTPUT:\n{tests.out[-TAIL_CAP:]}\n")
        r = self.cli("claude", [*self.tools.claude, "-p", "--model", st.verify_model, "--tools", "", "--output-format", "json"],
                     timeout=900, stdin_text=prompt, env=dict(common.tier1_env(), PATH=child_env()["PATH"]))
        try:
            text = json.loads(r.out)["result"]
            obj, _ = json.JSONDecoder().raw_decode(text, text.find("{"))
            verdict = str(obj["verdict"]).upper().replace(" ", "")
            reasons = [str(x) for x in obj.get("reasons", [])]
        except (ValueError, KeyError, TypeError, AttributeError):
            return self.stop(f"verifier reply did not parse (exit {r.code}); see logs")
        if verdict not in ("PASS", "PASS+NOTES", "FAIL"):
            return self.stop(f"verifier gave an unknown verdict {verdict!r}")
        st.verify_verdict, st.verify_notes = verdict, reasons
        if verdict != "FAIL":
            return self.ready(verdict)
        if st.fix_round >= st.max_fix:
            return self.stop("verifier FAIL at the fix-round cap")
        self.write_fix_prompt([f"- {x}" for x in reasons], "verifier reasons")
        return "FAIL", "Fix"

    def ready(self, outcome):
        self.st.ready_sha = self.git("rev-parse", "HEAD")
        return outcome, "NEXT"


def new_state(*, worktree, orch=None, spike=False, **kw):
    wt = os.path.realpath(worktree)
    kw.setdefault("base", "main")
    rc, sha, err = common.sh(["git", "-C", wt, "rev-parse", kw["base"]])
    if rc != 0:
        raise ValueError(f"cannot resolve base {kw['base']!r} in {wt}: {err.strip()[:120]}")
    if orch:
        fix = next((n for n in orch.get("nodes", []) if n.get("kind") == "Fix"), {})
        if "max_fix" not in kw:
            kw["max_fix"] = fix.get("max_rounds_spike", 1) if spike else fix.get("max_rounds", 3)
        kw.update(orch=orch, orch_digest=orchestration.digest(orch))
        kw.setdefault("stage", orch["nodes"][0]["id"])
    return State(worktree=wt, base_sha=sha.strip(), spike=spike, **kw)
