"""Task runner: build, check, review, fix and verify as a saved-state machine.

Each node runs one subprocess (bin/build, bin/review, the check command, claude -p) and the next node comes from exit codes and
parsed JSON only; no model decides the sequence. State is saved at every node boundary and around every subprocess, so a runner
killed at any point resumes at the node that was running. Stdlib only, like the rest of forge."""
import contextlib, fcntl, json, os, re, signal, subprocess, time
from dataclasses import asdict, dataclass, field

from . import common, events, findings, ledger, obs, reap

BIN = os.path.join(common.FORGE, "bin")
TERMINAL = ("Ready", "Stopped")
NODE_OUTCOME = {"skipped_green": "skipped", "clean": "pass", "PASS": "pass", "FAIL": "fail", "fix_required": "fail", "fix_required_at_cap": "fail"}
BUILD_EXIT = {0: "pass", 1: "fail", 75: "infra", 76: "incomplete", 124: "timeout"}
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
    leftovers: int = 0  # review findings that did not need a fix (Follow-ups in the Task note)
    verify_verdict: str | None = None
    verify_notes: list = field(default_factory=list)
    ready_sha: str | None = None
    stop_reason: str | None = None
    child_pgid: int | None = None  # process group of the subprocess in flight, for orphan cleanup
    child_start: int | None = None
    history: list = field(default_factory=list)  # [stage, outcome, seconds]


def run_dir(project, task):
    return common.state_dir("runner", ledger.safe(project), ledger.safe(task))


def load_state(rundir):
    with open(os.path.join(rundir, "state.json")) as f:
        return State(**json.load(f))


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


class Runner:
    def __init__(self, st, rundir, tools=None):
        self.st, self.dir, self.tools = st, rundir, tools or Tools()
        self.path = os.path.join(rundir, "state.json")
        self.trace = Trace(os.path.join(rundir, "trace.jsonl"), st.task)
        self.run_id, self.ev = reap.new_run_id(), None
        self.marker = {k: v for k, v in reap.mark(dict(os.environ), self.run_id).items() if k in ("FORGE_RUN_ID", "FORGE_OWNER_PID", "FORGE_RUN_PARENTS")}

    # state and process plumbing

    def save(self):
        common.write_atomic(self.path, json.dumps(asdict(self.st), indent=1))

    def run(self):
        """Run to a terminal stage ("Ready" or "Stopped") and return it. Raises Busy if another runner holds the Task."""
        fd = acquire(os.path.join(self.dir, "lock"))
        try:
            while self.st.stage not in TERMINAL:
                self._step()
        finally:
            os.close(fd)
            reap.reap_run(self.run_id, "run_end", self.st.project, self.st.task)
            obs.ship_detached()
        return self.st.stage

    def _step(self):
        st, name = self.st, self.st.stage
        if reap_orphan(st):
            print(f"[{name}] killed an orphaned subprocess left by the previous runner")
        st.attempt += 1
        self.save()
        t0 = time.monotonic()
        ev_attrs = {"stage": name, "attempt": st.attempt, "fix_round": st.fix_round}
        with events.span(f"node.{name}", st.project, st.task, ev_attrs) as ev, \
                self.trace.span("forge.task.step", node=name, attempt=st.attempt, fix_round=st.fix_round) as sp:
            self.ev = ev
            outcome, nxt = getattr(self, "node_" + name)()
            secs = time.monotonic() - t0
            sp.update(seconds=round(secs, 2), outcome=outcome)
            if NODE_OUTCOME.get(outcome, outcome) in events.OUTCOMES:
                ev.set(outcome=NODE_OUTCOME.get(outcome, outcome))
        st.history.append([name, outcome, round(secs, 2)])
        st.stage, st.attempt, st.child_pgid, st.child_start = nxt, 0, None, None
        self.save()
        print(f"[{name}] {outcome} -> {nxt}")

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

    def run_check(self):
        return self.cli("check", ["bash", "-lc", self.st.check], timeout=1800)

    @staticmethod
    def check_broken(r):
        with open(r.err_path) as f:
            return r.code in (126, 127) or bool(CHECK_BROKEN.search(r.out + f.read()))

    def brief_text(self):
        with open(self.st.brief) as f:
            return f.read()

    def write_fix_prompt(self, lines):
        st = self.st
        path = os.path.join(self.dir, f"fix-{st.fix_round + 1}.md")
        with open(path, "w") as f:
            f.write(f"Task {st.task}, fix round {st.fix_round + 1}.\n\nFix only the problems listed below. Change as little as possible. "
                    f"Run `{st.check}` until it passes, then commit.\n\nPROBLEMS:\n" + "\n".join(lines) +
                    f"\n\nThe original brief, for context only:\n\n{self.brief_text()}\n")
        st.pending_fix = path

    def run_builder(self, prompt_file, phase):
        st = self.st
        argv = [*self.tools.build, "--tier", str(st.tier), "--worktree", st.worktree, "--prompt-file", prompt_file,
                "--check", st.check, "--project", st.project, "--task", st.task, "--phase", phase]
        for flag, val in (("--tool", st.tool), ("--model", st.model), ("--scope", st.scope), ("--max-turns", st.max_turns)):
            if val:
                argv += [flag, str(val)]
        r = self.cli("build", argv, timeout=3600)
        with open(r.err_path) as f:
            err = f.read()
        m = FAMILY.search(err)
        if m:
            st.builder_family = m.group(1)
        st.build_outcome = BUILD_EXIT.get(r.code, f"exit{r.code}")
        if "fix-round cap" in err:
            return self.stop("bin/build refused: fix-round cap")
        if r.code == 75:
            return self.stop("builder infrastructure failure (quota, auth or hung); see logs, then `bin/runner resume`")
        return st.build_outcome, "Check"

    # nodes: each returns (outcome, next stage)

    def node_Preflight(self):
        """Run the check once before any builder spend: a check that cannot run would burn every fix round."""
        st = self.st
        if not os.path.isdir(st.worktree) or not self.git("rev-parse", "HEAD"):
            return self.stop(f"worktree {st.worktree} is not a git checkout")
        r = self.run_check()
        if self.check_broken(r):
            return self.stop(f"the check command cannot run (exit {r.code}); fix it before building")
        return ("green" if r.code == 0 else "red"), "Build"

    def node_Build(self):
        st = self.st
        r = self.run_check()
        if r.code == 0 and self.git("rev-parse", "HEAD") != st.base_sha:  # safe to run twice: the work is already there
            if self.git("status", "--porcelain"):
                return self.stop("the check is green but the worktree has uncommitted changes; commit them, then `bin/runner resume`")
            st.build_outcome = "skipped_green"
            return "skipped_green", "Check"
        return self.run_builder(st.brief, "build")

    def node_Check(self):
        st = self.st
        r = self.run_check()
        st.check_ok = r.code == 0
        if st.check_ok:
            return "pass", "Review"
        if self.check_broken(r):
            return self.stop(f"the check command cannot run (exit {r.code}); not spending a fix round on it")
        if st.fix_round >= st.max_fix:
            return self.stop(f"tests still failing after {st.max_fix} fix rounds")
        tail = "\n".join(common.redact(line) for line in r.out.splitlines()[-80:])
        self.write_fix_prompt(["The tests fail. Output tail:", tail])
        return "fail", "Fix"

    def node_Review(self):
        st = self.st
        out = os.path.join(self.dir, f"review-{st.reviews + 1}")
        argv = [*self.tools.review, "--base", st.base, "--out", out, "--project", st.project, "--task", st.task]
        if st.builder_family:
            argv += ["--builder", st.builder_family]
        if st.review_n:
            argv += ["--n", str(st.review_n)]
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
        blocking = [x for x in found if findings.needs_fix(x)]
        st.leftovers = len(found) - len(blocking) + len(data.get("deferred", []))
        if m.group(1) == "false":
            return "clean", "Verify"
        if st.fix_round >= st.max_fix:  # at the cap rebuild nothing: the verifier judges the current head
            return "fix_required_at_cap", "Verify"
        self.write_fix_prompt([f"- [{x['severity']}] {x['file']}:{x['line']} {x['claim']} (evidence: {x['evidence'] or 'none'})"
                               for x in blocking])
        return "fix_required", "Fix"

    def node_Fix(self):
        st = self.st
        st.head_before_fix = self.git("rev-parse", "HEAD")
        outcome, nxt = self.run_builder(st.pending_fix, "fix")
        if nxt == "Check":
            st.fix_round += 1
        return outcome, nxt

    def node_Verify(self):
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
        self.write_fix_prompt([f"- {x}" for x in reasons])
        return "FAIL", "Fix"

    def ready(self, outcome):
        self.st.ready_sha = self.git("rev-parse", "HEAD")
        return outcome, "Ready"


def new_state(*, worktree, **kw):
    wt = os.path.realpath(worktree)
    kw.setdefault("base", "main")
    rc, sha, err = common.sh(["git", "-C", wt, "rev-parse", kw["base"]])
    if rc != 0:
        raise ValueError(f"cannot resolve base {kw['base']!r} in {wt}: {err.strip()[:120]}")
    return State(worktree=wt, base_sha=sha.strip(), **kw)
