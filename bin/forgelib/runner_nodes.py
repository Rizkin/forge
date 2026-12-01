"""The runner's orchestration-only nodes: Doc, Brief, Ralph, Verify with tools, PR, CI, Gate, Merge, and the hard stops that end at a
gate. Mixed into runner.Runner; uses its helpers (cli, git, note, stop, nxt, st, cur). Standard library only.

Every model call here goes through `claude -p` on the subscription, never a local model (E9), and everything sent is redacted first.
A hard stop (verifier FAIL at the cap, CI failing at the cap, a second exit 76, a refused merge, a moved head) is an AwaitingGate with a
gate file, never Ready. Approve = retry the node that stopped (its counters reset); reject = Stopped.
"""
import json, os, re, tempfile, time
from . import agentguard, checks, common, gates, irreversible, prompts, rights, vault

NOTE_CAP, DIFF_STAT_CAP, CI_TRIES = 6000, 3000, 3
VERDICT = re.compile(r"^\s*VERDICT:\s*(PASS_NOTES|PASS\+NOTES|PASS|FAIL)\b", re.M)
BRIEF_RULES = """## Rules for this run (fixed)

- TDD: red before green, one seam, one test, one minimal implementation per cycle, vertical slices, never all tests first. Tests verify behavior through public interfaces; expected values come from independent literals; mock only at system boundaries (reference/tdd-rules.md).
- Comments: reference/comments.md.
- Throughput check before starting: blocking first steps, independent workstreams, shared mutable state, smallest safe decomposition.
- Never read or send `.env` or secrets. Stay in the worktree. Commit small, message states why.
- Never launch another agent CLI or model (opencode, codex, claude, kimi, cmd, command-code, pi, directly or through `uv run`, `npx`, `bunx`, `bash -c`): it would run outside the lane caps, the usage ledger and review. Do the work yourself.
- Done = acceptance criteria met, tests green, diff self-reviewed against reference/red-flags.md.
"""
TASK_DOC_RULES = ("Write the Task doc for the Task note below, following the template exactly. Plain words, short sentences, define a term the "
                  "first time you use it. No secrets, no telemetry, no copied source material. Reply with the Markdown document only.")
VERIFY_RULES = ("VERIFY\nYou are an independent verifier, not the author, working in this Task's worktree with read and shell tools. "
                "Rerun the checks and run the real behavior: the tests, the type checker and linter if the project has them, and each acceptance "
                "criterion in the brief. Do not edit anything. Do not start another agent.\n"
                "PASS: every criterion met. PASS_NOTES: met, with non-blocking notes. FAIL: a criterion is not met, a test fails, or you could not "
                "run the tests or check a criterion. A linter or type checker that is not installed or not permitted is a note, never a FAIL. "
                "Run each shell command as its own Bash call: a chained command (&&, ;, |) is refused unless every part of it is allowed.")
VERDICT_LINE = "End your reply with exactly one line: VERDICT: PASS or VERDICT: PASS_NOTES or VERDICT: FAIL, then the reasons above it."
BLAST_RULES = ("BLAST_RADIUS\nIn one short paragraph: is this change a one-way or two-way door, who or what is affected if it is wrong, and the "
               "one fact it is safe because of. Plain words. No preamble.")


def _result(out):
    """The text of a `claude -p --output-format json` reply, or None."""
    try:
        r = json.loads(out)["result"]
        return r if isinstance(r, str) else None
    except (ValueError, KeyError, TypeError):
        return None


def _added(text):
    return "\n".join("+" + line for line in text.splitlines())


class NodesMixin:
    # plumbing

    def telem(self, *args):
        """bin/telemetry start / phase / end, fail-open and only when bin/runner gave us the tool."""
        if not self.tools.telemetry:
            return
        st = self.st
        common.sh([*self.tools.telemetry, *args, "--project", st.project, "--task", st.task], timeout=20, cwd=st.worktree)

    def instruction(self, default):
        """The current node's instruction text: the project copy Forge/<project>/Prompts/<node id>.md, else templates/nodes/<kind>.md, else `default`."""
        n = self.cur or {}
        return prompts.load(self.cfg, self.st.project, n.get("id"), n.get("kind"), default)

    def note_text(self):
        """The Task note as the vault has it, redacted and capped; "" when there is none."""
        if not self.cfg:
            return ""
        path = vault.find_task_note(self.cfg, self.st.project, self.st.task)
        if not path:
            return ""
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                return common.redact_block(f.read(), NOTE_CAP)
        except OSError:
            return ""

    def model_call(self, name, prompt, *, model, tools="", timeout=900, extra=()):
        """One `claude -p` call on the subscription with the prompt on stdin. (text, Cli); text is None when the call failed."""
        from . import runner as R
        argv = [*self.tools.claude, "-p", "--model", model, "--output-format", "json", "--tools", tools, *extra]
        r = self.cli(name, argv, timeout=timeout, stdin_text=prompt, env=dict(common.tier1_env(), PATH=R.child_env()["PATH"]))
        return (_result(r.out) if r.code == 0 else None), r

    def gate_wait(self, gate, summary, on_approve, reset=None):
        """Hold the run at a gate: a gate file for the UI and chat, the Task note blocked, state AwaitingGate."""
        st, node = self.st, self.cur["id"]
        st.gate = {"gate": gate, "node": node, "summary": summary, "on_approve": on_approve, "reset": reset or {}, "decision": None}
        st.held_at = on_approve
        from . import runner as R
        common.write_atomic(R.gate_path(st.project, st.task, node), json.dumps(
            {"gate": gate, "task": st.task, "node": node, "summary": summary, "options": ["approve", "reject"], "asked_at": common.iso()}, indent=1))
        self.note({"status": "blocked", "blocked_reason": f"{'HARD' if gate == 'hard_stop' else gate}: {summary}"})
        return "hard", "AwaitingGate"

    def hard_stop(self, reason, reset=None, on_approve=None):
        """A hard stop is a gate in an orchestration run (the user decides), a plain Stopped in the legacy pipeline."""
        if not self.st.orch:
            return self.stop(reason)
        return self.gate_wait("hard_stop", reason, on_approve or self.cur["id"], reset)

    # D7: Build

    def build_with_retry(self, prompt_file, phase, tier=None):
        outcome, nxt = self.run_builder(prompt_file, phase, tier=tier)
        st = self.st
        if not st.orch or st.build_outcome != "incomplete":
            return outcome, nxt
        retry = (self.cur or {}).get("retry_incomplete_turns", 160)
        if not st.retried_incomplete:
            st.retried_incomplete = True
            self.save()
            outcome, nxt = self.run_builder(prompt_file, phase, max_turns=retry, tier=tier,
                                            changed=f"turn limit raised to {retry} after the first run ended incomplete")
            if st.build_outcome != "incomplete":
                return outcome, nxt
        return self.hard_stop("Task too large for one builder run; needs a split", reset={"retried_incomplete": False})

    # D2: Doc

    def node_Doc(self):
        st = self.st
        if gates.refusal(st.worktree, st.project, st.task, "build", 1, budget=False) is None:
            return "skipped", "NEXT"  # the doc is already on the pushed branch
        template_path = os.path.join(common.FORGE, "templates", "task-doc.md")
        with open(template_path, encoding="utf-8") as f:
            template = f.read()
        model = ((self.cur or {}).get("agent") or {}).get("model", "opus")
        prompt = f"WRITE_TASK_DOC\n{self.instruction(TASK_DOC_RULES)}\n\nTEMPLATE:\n{template}\n\nTASK NOTE ({st.task}):\n{self.note_text()}\n"
        text, r = self.model_call("claude", prompt, model=model)
        if not text or not text.strip():
            return self.stop(f"the Task doc could not be written (the Opus call failed, exit {r.code}); see logs")
        if common.scan(_added(text)):
            return self.stop("the Task doc contains something that looks like a secret; not committing it")
        rel = gates.task_doc(st.task)
        path = os.path.join(st.worktree, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text.rstrip("\n") + "\n")
        name, email = common.git_identity(st.worktree)
        branch = self.git("rev-parse", "--abbrev-ref", "HEAD")
        steps = [["add", "--", rel], ["-c", f"user.name={name}", "-c", f"user.email={email}", "commit", "-q", "-m", f"docs: {st.task} architecture and process", "--", rel],
                 ["push", "-q", "-u", "origin", branch]]
        for s in steps:
            rc, _, err = common.sh(["git", "-C", st.worktree, *s], timeout=120)
            if rc:
                return self.stop(f"the Task doc could not be committed and pushed ({common.redact(err, 160)})")
        return "pass", "NEXT"

    # D3: Brief

    def node_Brief(self):
        st = self.st
        extra = ""
        if st.brief and os.path.isfile(st.brief):
            with open(st.brief, encoding="utf-8", errors="replace") as f:
                extra = "\n\n## Extra brief from the caller\n\n" + common.redact_block(f.read(), 20_000)
        text = (f"# Brief for Task {st.task}\n\n## Task note\n\n{self.note_text() or '(no Task note found in the vault)'}\n\n"
                f"Task doc: {gates.task_doc(st.task)} (read it first).\n\n{self.instruction(BRIEF_RULES).rstrip(chr(10))}\n{extra}")
        path = os.path.join(self.dir, "brief.md")
        common.write_atomic(path, text)
        st.brief = path
        return "pass", "NEXT"

    # Ralph (Tier 4)

    def node_Ralph(self):
        st = self.st
        n = self.cur
        r = self.run_check()
        if r.code == 0 and self.work_files() and not self.dirty():
            return "skipped_green", "Check"
        argv = [*self.tools.ralph, "--worktree", st.worktree, "--prompt-file", st.brief, "--check", st.check, "--project", st.project,
                "--task", st.task, "--phase", "build"]
        r = self.cli("ralph", argv, timeout=4 * 3600)
        self.copy_learnings()
        if r.code == 0:
            return self.not_empty("pass", "Check", "Ralph")
        if r.code == 75:  # quota, auth or hung on the Tier 4 route: take over at the orchestration's takeover tier
            tier = int(n.get("takeover_tier", 2))
            return self.not_empty(*self.build_with_retry(st.brief, "build", tier=tier))  # the one shared retry (F04)
        if r.code == rights.EXIT:  # bin/ralph passes bin/build's stderr through, so the HARD line is in its log
            try:
                with open(r.err_path, encoding="utf-8", errors="replace") as f:
                    req = rights.from_stderr(f.read()) or "see the builder's log"
            except OSError:
                req = "see the builder's log"
            return self.hard_stop(f"change request from the builder (past the G2 commitment boundary): {req}")
        return self.stop(f"bin/ralph failed (exit {r.code}); see logs")

    def copy_learnings(self):
        path = os.path.join(self.st.worktree, ".forge-ralph", "learnings.md")
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                lines = [common.redact(x, 300) for x in f.read().splitlines() if x.strip()][:30]
        except OSError:
            return
        if lines:
            self.note(section="## Tier 4 learnings", lines=lines)

    # D6: baseline

    def baseline(self):
        """Failing test ids on the base commit, run once in a throwaway detached worktree."""
        st = self.st
        if st.baseline_ids is None:
            tmp = tempfile.mkdtemp(prefix="forge-base-")
            ids = []
            try:
                rc, _, _ = common.sh(["git", "-C", st.worktree, "worktree", "add", "-q", "--detach", tmp, st.base_sha], timeout=120)
                if rc == 0:
                    rc, out, err = common.sh(["bash", "-lc", st.check], timeout=1800, cwd=tmp)
                    ids = checks.failing_ids(out + err) if rc else []
            finally:
                common.sh(["git", "-C", st.worktree, "worktree", "remove", "--force", tmp], timeout=60)
            st.baseline_ids = ids
            self.save()
        return st.baseline_ids

    def accepted_baseline(self):
        """The failing test ids the project has accepted as red on main: [projects.<name>].baseline_failures (stages/5-validate.md)."""
        proj = ((self.cfg or {}).get("projects") or {}).get(self.st.project) or {}
        return {str(x) for x in proj.get("baseline_failures", [])}

    def new_failures(self, r):
        """The failing test ids that count as this Task's; None when the output names no test, so nothing can be compared.
        Only a test the project has accepted as red, that also fails on the base commit, and whose file the Task did not touch, is excused
        (D6). A test that fails because the Task's own module does not exist yet is a legitimate red, never a baseline failure."""
        with open(r.err_path) as f:
            ids = checks.failing_ids(r.out + f.read())
        if not ids:
            return None
        accepted = self.accepted_baseline()
        if not accepted:
            return ids
        excused = set(self.baseline()) & accepted
        touched = set(self.git("diff", "--name-only", f"{self.st.base}...HEAD").split())
        return [i for i in ids if i not in excused or i.split("::")[0] in touched]

    def work_files(self):
        """Files the Task changed since it started, not counting its own Task doc (the Doc node commits that before any builder runs)."""
        st = self.st
        names = set(self.git("diff", "--name-only", f"{st.base_sha}...HEAD").split())
        return names - {gates.task_doc(st.task)}

    def empty_change(self):
        """True when the Task changed nothing: no committed work beyond the doc and a clean worktree."""
        return not self.work_files() and not self.dirty()

    def not_empty(self, outcome, nxt, who="the builder"):
        """A builder that changed nothing stops here: the reviewers would be sent an empty diff (orchestration runs only)."""
        if self.st.orch and nxt == "Check" and self.empty_change():
            return self.stop(f"empty diff: {who} changed nothing")
        return outcome, nxt

    def only_baseline_failures(self, r):
        new = self.new_failures(r)
        if new is None or new:
            return False
        self.st.baseline_failed = True
        with open(r.err_path) as f:
            ids = checks.failing_ids(r.out + f.read())
        self.note(section="## Follow-ups", lines=[f"- check also fails on the base commit (not this Task's): {i}" for i in ids[:20]])
        return True

    # D5: Verify

    def skills_brief(self):
        r = common.sh([*self.tools.skills, "brief", "--project", self.st.project, "--task", self.st.task, "--field", "verify_skills"], timeout=60)
        return common.redact_block(r[1], 6000) if r[0] == 0 else ""

    def verify_with_tools(self):
        st, n = self.st, self.cur or {}
        if st.verify_model == "none":
            return self.hard_stop("verification is required for an orchestration run", on_approve=self.cur["id"])
        r = self.run_check()
        if self.check_broken(r):
            return self.stop(f"the check command cannot run (exit {r.code}); the verifier did not run")
        if r.code != 0 and not self.only_baseline_failures(r):
            return self.verify_failed([f"the Task's check fails (exit {r.code})"])
        check_line = "The Task's check passed." if r.code == 0 else "The Task's check fails only on tests the base commit also fails (not this Task's)."
        skills = self.skills_brief()
        prompt = (f"{self.instruction(VERIFY_RULES)}\n{VERDICT_LINE}\n\n"
                  f"{check_line}\n\nBRIEF:\n{common.redact_block(self.brief_text(), 20_000)}\n"
                  + (f"\nVERIFY SKILLS:\n{skills}\n" if skills else ""))
        model = (n.get("agent") or {}).get("model") or st.verify_model
        extra = ["--permission-mode", "dontAsk", "--add-dir", st.worktree, "--allowedTools", *agentguard.verify_allowed(st.check),
                 "--disallowedTools", *agentguard.VERIFY_DENIED]
        text, r = self.model_call("claude", prompt, model=model, tools=agentguard.VERIFY_TOOLS, timeout=1800, extra=extra)
        m = VERDICT.findall(text or "")
        verdict = m[-1].upper().replace("_", "+") if m else "FAIL"
        reasons = [common.redact(x, 300) for x in (text or "no usable reply from the verifier").strip().splitlines()[-6:] if x.strip()
                   and not VERDICT.match(x)][:5]
        if verdict == "FAIL":
            return self.verify_failed(reasons or ["the verifier gave no verdict"])
        st.verify_verdict, st.verify_notes = verdict, reasons
        outcome = self.ready(verdict)
        st.verified_sha = st.ready_sha
        return outcome

    def verify_failed(self, reasons):
        st, n = self.st, self.cur or {}
        st.verify_verdict, st.verify_notes = "FAIL", reasons
        if n.get("on_fail") == "hard_stop" or self.fix_used() >= st.max_fix:
            return self.hard_stop("verifier FAIL at the fix-round cap", reset={"fix_round": 0})
        self.write_fix_prompt([f"- {x}" for x in reasons], "verifier reasons")
        return "FAIL", "Fix"

    # D8: PR

    def blast_radius(self):
        st = self.st
        if (self.cur or {}).get("blast_radius", "opus") != "opus":
            return "blast radius: not assessed (off in the orchestration)"
        stat = common.sh(["git", "-C", st.worktree, "diff", "--stat", f"{st.base}...HEAD"], timeout=60)[1][:DIFF_STAT_CAP]
        prompt = (f"{self.instruction(BLAST_RULES)}\n\n"
                  f"DIFF STAT:\n{common.redact_block(stat)}\n\nTASK NOTE:\n{self.note_text()}\n")
        text, _ = self.model_call("claude", prompt, model="opus", timeout=300)
        text = common.redact(text or "", 900)
        return text or "blast radius: not assessed (the assessment failed)"

    def pr_body(self, blast):
        st = self.st
        stat = common.sh(["git", "-C", st.worktree, "diff", "--stat", f"{st.base}...HEAD"], timeout=60)[1][:DIFF_STAT_CAP]
        note = self.note_text()
        why = next((x.strip() for x in note.split("\n\n") if x.strip() and not x.startswith(("---", "#", "type:", "id:"))), "See the Task note.")
        return (f"Task: {st.task}\n\n## Why\n{common.redact(why, 600)}\n\n## What changed\n```\n{common.redact_block(stat)}\n```\n\n"
                f"## Scope\nWhat the Task note lists; nothing else.\n\n## Merge danger\n{blast}\n\n## Verification\n"
                f"Check: {'green' if st.check_ok else 'see Task note'}. Review: {st.review_gate or 'not run'}. Verifier verdict: {st.verify_verdict or 'not run'}.\n")

    def node_PR(self):
        st = self.st
        branch = self.git("rev-parse", "--abbrev-ref", "HEAD")
        rc, _, err = common.sh(["git", "-C", st.worktree, "push", "-q", "-u", "origin", branch], timeout=180)
        if rc:
            return self.hard_stop(f"could not push the branch ({common.redact(err, 160)})")
        if st.pr_number:  # a resume: the PR is open, the push above carried any new commit
            return "pass", "NEXT"
        body = os.path.join(self.dir, "pr-body.md")
        common.write_atomic(body, self.pr_body(self.blast_radius()))
        title = f"{st.task}: " + (vault.title_of(self.note_text()) or "change")
        r = self.cli("gh", [*self.tools.gh, "pr", "create", "--title", title[:68], "--body-file", body, "--base", st.base, "--head", branch], timeout=180)
        m = re.search(r"https?://[^/\s]+/([^/\s]+/[^/\s]+)/pull/(\d+)", r.out)
        if r.code != 0 or not m:
            return self.hard_stop(f"gh pr create failed (exit {r.code})")
        st.repo, st.pr_number, st.pr_url = m.group(1), int(m.group(2)), m.group(0)
        return "pass", "NEXT"

    # CI

    def node_CI(self):
        st = self.st
        owner, repo = st.repo.split("/", 1)
        sha = self.git("rev-parse", "HEAD")
        pause = float(os.environ.get("FORGE_CI_RETRY_PAUSE", "30"))
        while st.ci_tries < CI_TRIES:
            st.ci_tries += 1
            self.save()
            w = self.cli("watch-pr", [*self.tools.watch_pr, "--owner", owner, "--repo", repo, "--pr", str(st.pr_number)], timeout=3600)
            if w.code == 0:
                g = self.cli("ci-gate", [*self.tools.ci_gate, st.repo, sha], timeout=900)
                if g.code == 0:
                    return "pass", "NEXT"
            if st.ci_tries < CI_TRIES and pause:
                time.sleep(pause)
        return self.hard_stop(f"CI is still not green after {CI_TRIES} tries", reset={"ci_tries": 0})

    # Gate (G3)

    def ask_irreversible(self, hunks):
        prompt = ("IRREVERSIBLE?\nDoes this change do anything that cannot be undone (drops or rewrites data, deletes files for good, "
                  "publishes, deploys, force-pushes)? Answer with the line `irreversible: true` or `irreversible: false`, then one line why.\n\n"
                  f"CHANGED HUNKS:\n{hunks}\n")
        text, _ = self.model_call("claude", prompt, model="opus", timeout=300)
        return text

    def node_Gate(self):
        st, n = self.st, self.cur
        gate, when = n["gate"], n.get("when") or "always"
        on_approve = self.nxt(n["id"])
        if when != "irreversible_in_diff":
            return self.gate_wait(gate, f"{gate} needs your approval", on_approve,
                                  reset={"g3_sha": self.git("rev-parse", "HEAD")} if gate == "G3" else None)
        try:
            diff, _ = common.get_diff(st.base, cwd=st.worktree)
        except Exception:
            return self.gate_wait(gate, "could not read the diff to scan it", on_approve)
        hosts = ((self.cfg or {}).get("projects", {}).get(st.project, {}) or {}).get("production_hosts", [])
        decision, reason = irreversible.check(diff, ask=self.ask_irreversible, prod_hosts=hosts)
        head = self.git("rev-parse", "HEAD")
        if decision == "pass":
            if gate == "G3":
                st.g3_sha = head
            return "pass", "NEXT"
        return self.gate_wait(gate, reason, on_approve, reset={"g3_sha": head} if gate == "G3" else None)

    # Merge

    def node_Merge(self):
        st, n = self.st, self.cur
        head = self.git("rev-parse", "HEAD")
        if not st.verified_sha or st.verify_verdict not in ("PASS", "PASS+NOTES") or head != st.verified_sha:
            return self.hard_stop("the head moved since the verifier passed it; verify again before merging", reset={"fix_round": 0},
                                  on_approve=self.to("Verify") or n["id"])
        if st.g3_sha != head and any(x.get("kind") == "Gate" and x.get("gate") == "G3" for x in self.nodes):
            target = next((x["id"] for x in self.nodes if x.get("kind") == "Gate" and x.get("gate") == "G3"), n["id"])
            return self.hard_stop("G3 has not cleared this head", on_approve=target)
        g = self.cli("ci-gate", [*self.tools.ci_gate, st.repo, head], timeout=900)
        if g.code != 0:
            return self.hard_stop("CI is not green for the head right before the merge", reset={"ci_tries": 0}, on_approve=self.to("CI") or n["id"])
        method = {"squash": "--squash", "merge": "--merge", "rebase": "--rebase"}.get(n.get("method", "squash"), "--squash")
        m = self.cli("gh", [*self.tools.gh, "pr", "merge", str(st.pr_number), method, "--match-head-commit", head, "--delete-branch"], timeout=300)
        if m.code != 0:
            return self.hard_stop(f"gh pr merge refused (exit {m.code})")
        self.note({"status": "done", "pr": st.pr_url, "updated": common.now().strftime("%Y-%m-%d")})
        self.telem("end")
        return "pass", "NEXT"
