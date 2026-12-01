# Backlog

## C7 prior art: review minors (deferred by product owner 2026-11-30)
- `bin/forgelib/priorart.py`: URLs inside a `failed:` reason count as recorded results, so they pass as evidence. Deferred by product owner 2026-11-30.
- `bin/forgelib/priorart.py`: with every source failed and waived, a `build | no results` row passes, though no search returned zero results. Deferred by product owner 2026-11-30.
- `bin/forgelib/priorart.py`: `SEARCH` accepts a whitespace-only query, so an empty query counts as a recorded search. Deferred by product owner 2026-11-30.
- `bin/forgelib/priorart.py`: note sections for undeclared capabilities (template leftovers, drifted headings) are ignored rather than refused. Deferred by product owner 2026-11-30.
- `bin/forgelib/priorart.py`: the 10-line `## Prior art` cap counts non-blank lines only. Deferred by product owner 2026-11-30.
- `bin/priorart`: `--project` and `--epic` are not validated, so `..` reads outside `<vault>/Forge/` (read-only). Deferred by product owner 2026-11-30.
- `stages/2-specify.md`: the 3-line `**Prior art:**` block on `new_capability: yes` is not budgeted against the Task's 25-visible-line cap. Deferred by product owner 2026-11-30.
- `tests/test_priorart.py`: no tests for a URL in a failed reason, an empty query, an ignored undeclared section, or the hash changing on capabilities or skill_work; the CLI tests use `/tmp`, not `~/scratch/forge-testbed`, and never clean up. Deferred by product owner 2026-11-30.

## C8 brief: review minors (Opus review of e61070a, 2026-11-30)
- `bin/forgelib/brief.py`: only a value that is wholly `<...>` counts as unfilled. A partly edited value (`free <tier>`) or filler (`TBD`, `..`, `1. none; 2. none; 3. none`) passes.
- `bin/forgelib/brief.py`: the one-sentence rule refuses an outcome with an abbreviation (`e.g. by tag`, `Mr. Smith`).
- `bin/forgelib/brief.py`: a `;` inside a constraint value (`privacy: local only; no telemetry`) is refused, and the message does not say the `;` is the cause.
- `bin/forgelib/priorart.py`: the brief joins the G1 hash, so any Epic approved under C7 needs a Brief and a new G1. C7 is not shipped, so no live Epic is affected, but the refusal still says "prior art changed" when the brief changed.
- `tests/test_priorart.py`: the brief-changed build test asserts gate_epic's fixed prefix, which any refusal prints, not the hash mismatch.

## C11 decision rights: review minors (Opus review of 983e1c4, 2026-11-30)
- `bin/build` Command Code path: the obs span closes as `pass` on rc 0 before the change-request check records `fail`.
- `bin/build` Command Code path: an out-of-scope write exits 1 first, so a change request in the same reply is dropped without a word.
- `bin/forgelib/rights.py`: a marker line anywhere in the reply counts, which is looser than "ends with"; the marker is case-sensitive (`Change request:` is missed).
- `bin/runner`: approving the hard stop reruns the same brief, so the builder will likely ask again unless the user edits it.
- A change request in a fix round writes a ledger `fail` with that round's attempt, so it uses up a fix round.
- `bin/ralph`: on 78 the iteration span stays open until `obs_end` closes it as `error`; the step outcome is `fail`, not its own value.
- `stages/4-build.md` says to copy the stderr line into `blocked_reason`; the runner writes its own wording. Harmless.
- `bin/forgelib/rights.py` (round 2): a null slot with a reason still counts as a request (`CHANGE REQUEST: none (all within scope)`, `nothing to change`).
- Test gaps: no end-to-end test of the opencode path (text parts now joined with newlines for the marker) or of `bin/ralph` exiting 78 (it needs the Z.ai secret).

## C9 sign-off: G4 enforcement (PO 2026-11-30)
- G4 runs only when Stage 6 calls bin/signoff; hook it into any release or deploy script once one exists.

## Overnight allow rules (PO 2026-11-30)
- The overnight allow rule FORGE_CONFIG=/home/rizwa/scratch/* had a * in a variable's value; use exact values next time.

## C12 pinned-copy guard: Astra round-1 major (deferred, pending PO confirmation 2026-11-30; FIXED 2026-11-30 by runbook 3)
- `bin/forgelib/checks.py`: `live-forge-pinned` compared `git rev-parse forge-stable` with the HEAD commit hash, but an annotated tag makes rev-parse return the tag object's hash, so a clean checkout at the pinned commit reported false drift forever. Deferred as SMALL, pending PO confirmation: the check's own fix text says to create a lightweight tag, the check is optional-level and fails closed. Runbook 3's read-only checker (forge-runbook-2026-11-30c/check-c12.txt) promoted it to MAJOR ("if the guard is ever promoted to required, it blocks a valid pin"), so it was fixed overnight in f6e9dd4: the check now resolves `forge-stable^{commit}` and a red-first test with an annotated tag pins it; decision row in proposals/overnight-decisions.md, pending PO confirmation.

## C6 acceptance: Astra round-2 stage-order major (deferred, pending PO confirmation 2026-11-30; FIXED 2026-11-30 in 0ea6e50 — the paragraph now follows step 7)
- `stages/5-validate.md`: the Story-level flow check (C6) paragraph sits between step 6 (Merge) and step 7 (Record), while `bin/acceptance record/check` refuse until every Task is done, so a session that defers the Task's `status: done` write to step 7 meets a refusal at the paragraph. Deferred as SMALL, pending PO confirmation: `reference/merge-safety.md:11` sets `status: done` at the merge in step 6, before the paragraph (the Command Code checker traced the same wiring and called the order fine), the refusal is fail-closed and names the undone Task, and Stage 6's G4 re-runs `bin/acceptance check` per Story before `bin/signoff`, so nothing releases unverified. Fix when confirmed: move the C6 paragraph after step 7 so the check runs once the last Task is recorded done, keeping Story completion conditional on it (the rewrite in the runbook folder's step7a-fix-build.txt has it).

## C6 stale-pack fix and C12 tag hint: minors (2026-11-30, not reviewed)
- `bin/forgelib/acceptance.py`: a Task's `updated` is a date, so two edits to a Task on the same day (status unchanged) keep the same digest; the Task's own status and name still bind, and `updated` is what the stage-5 record step writes.
- `bin/forgelib/acceptance.py`: the binding covers only the examples table and Task rows, not the Story's other body text or a Task's content, so a changed ticket body with the same `updated` is not seen.
- `bin/forgelib/checks.py`: the tag-move hint is the bare command with the explanation in the detail (the 120-character hint cap); a live path longer than about 85 characters would still cut the end of the command.
- `README.md` / `reference/prerequisites.toml`: the generated prerequisites text still describes the pin refusal without the tag-move command; `bin/checks --render-docs` writes into the live vault, so it was not run.

## bin/review
- `--base` defaults to `main`, but this repo's main branch is `master`.
- It reviews only `git diff BASE...HEAD`; it cannot review plain text (a pasted diff or a document) without a diff.

## C6 acceptance: build and verify minors (pending PO confirmation 2026-11-30)
- `bin/forgelib/acceptance.py`: the "never the builder" guard is a name check on the pack's `by` field (`verifier` required, `builder`/`tier N` refused), not authentication; Stage 5's "a fresh verifier — never the builder" is the real enforcement.
- `bin/forgelib/acceptance.py`: `_replace` swaps only the first sentinel pair, so a hand-crafted Story note holding two packs keeps a second stale pack that `check` ignores (it reads only the first block); `record` itself always leaves exactly one.
- `bin/signoff`: G4 still checks only the sign-off record; the Story acceptance pack is enforced by the Stage 6 sequence (`bin/acceptance check` before `bin/signoff`), so hook it into code once a release script exists, like the C9 G4 row above.

## C12 dogfood guard: last C6-fix review (OpenAI, final, no more rounds) — separate clone of forge (deferred, pending PO confirmation 2026-11-30)
- Finding (major as labelled, unproven: no evidence given): `targets_forge()` in `bin/forgelib/checks.py` compares git-common-dir paths, so a worktree of forge is detected but a separate `git clone` of forge is not. Run from the pinned live copy against such a clone with no forge-stable tag, preflight only warns and can pass. Its docstring and commit dac6ece say "clone", which overclaims: only worktrees are tested (`tests/test_dogfood_target.py`).
- Call: SMALL, not HARD. The guard exists so a Task cannot break the tool that runs it. A separate clone has its own files and its own git data, so editing it cannot touch the running or pinned copy; the unsafe case (running copy is the target) is still caught, and a run from the pinned copy already satisfies "use the pinned copy". The cost is a missed refusal or warning for an unusual setup, not lost data or a wrongly allowed irreversible action.
- Fix when confirmed: also match a target whose root commit(s) equal the live copy's (`git rev-list --max-parents=0 HEAD`), red first with a test that uses `git clone`; and correct the docstring if not built.
- This is the last review of the C6 fixes (PO: no more rounds); nothing was changed in code.

## Astra v2-fixes majors fixes: minors (2026-11-30, not reviewed)
- `bin/forgelib/stack.py`: the legacy skew window (-2..+30 s) is a judgement call; a master service started under heavy load more than 30 s before its record was written would stay unreadable (down would not stop it) and need a manual kill.
- `bin/forgelib/lanes.py`: launch() and start() now both check free_lane(tid); the duplicate check in launch() could go, but it also gates fresh Tasks before tier_ok, so it was left.

## C1 failure budget: minors (2026-11-30, not reviewed)
- Calibration (PO decision 7) was not produced: `bin/budget calibrate` needed an approval the unattended session could not get. Defaults stay UNCALIBRATED; `proposals/budget-calibration.md` says how to finish.
- `stop_reason: po-decision` is written by `budget.halt` and nothing clears it when the PO resumes the Task; the next status change should clear it.
- Approving the runner's hard_stop gate for a budget stop reruns the same Build and is refused again until the PO changes the ticket or the `[budget]` limits.
- `cost_usd` in the note counts transcripts; the budget's cost ceiling counts ledger rows only, so the two numbers differ (documented in README).
- The `changed` ledger field (what an attempt touched) is accepted by `ledger.log` but nothing fills it yet, so the escalation block's "what was tried" lists attempt kinds, not files.
- `bin/budget show` prints the stop reason in short form only; `halt` is fail-open, so a vault that is down leaves the stop on stderr and in the runner but not in the note.
- The budget stop for a tier-3 non-glm tool (opencode, command-code) uses that tier's limits; only `glm` counts as tier 2 for `attempt_type`.
- Tests: the two runner tests were not run red against the old runner; the budget unit tests were written after `budget.py` existed, so only the gate, ledger, build and render hooks were seen failing first.
- C3 standup line: a chat ping when a Task crosses 100% is not built (PO decision 2026-11-30: "the terminal" is the lane log plus `_status.md`); add one later if the lane log is not watched.
- C3 minors (2026-11-30, not reviewed): (1) the `now <id>:` line in `_status.md` is rebuilt when the Task's ledger changes or on the five-minute forced write, so its elapsed minutes can lag by up to five minutes. (2) A crossing is printed when a builder attempt ends, so a Task that crosses the minutes ceiling while idle prints nothing until the next attempt (the refusal still stops it). (3) One occurrence of an error does not count toward the same-error line (a repeat does), so with `max_identical_errors = 2` that line prints only at 100%. (4) The Now section lists only `doing` and `blocked` Tasks; a `todo` Task with `needs_user` set by hand is not shown. (5) The crossing check uses ledger cost, not transcript cost, so it can differ from `cost_usd` in the note (same as C1). (6) Not proved on `~/scratch/forge-testbed` by a live scheduler run (see runbook-log).
- C2 minors: (1) budget.stated() placeholder detection is a heuristic (a long meaningless sentence passes). (2) A repeated runner statement hard-stops through the gate instead of rewording. (3) The lanes <rundir>/changed file is consumed by the next builder run, so a re-tier followed by a non-build node would hold it. (4) Other test classes may shadow unittest methods the way Escalation.fail did; a grep for def fail/error in tests would find them.

## C3 last Astra review (C3-astra2.txt): one major left open, called SMALL (2026-11-30)
- DEFERRED, pending PO confirmation. `budget.crossed_line` (bin/forgelib/budget.py:497) takes `began` from the first builder row of this attempt, but `ledger.log` writes that row after the run ends. Events logged during the run (for example an error at 10:16 while attempt 2 runs 10:00 to 10:19) stay in the "before" snapshot, so the 50% minutes crossing can be omitted from the standup line. Astra reproduced it with mocked ledger rows: 19/30 min printed only "crossed 50% of attempts". Fix when confirmed: record the real attempt-start time (bin/build writes it before the run, or the row carries a start field) and exclude every event after it from "before". Why SMALL: it only drops a notification line in one timing case; no data is lost, nothing irreversible is allowed, the refusal and halt (C1) still use the full ledger and still stop the Task at 100%, and the cost and attempt lines still print. Same class as the earlier crossing fix (which of "before" and "after" a row belongs to), so one fix should cover both.

## Live G1 run findings (2026-11-30, deferred, pending PO confirmation)
- Fail closed on red checks is only an instruction: in the live G1 run, Shape continued with 7 blocking bin/checks items red, against SKILL.md. Consider enforcing it in code at Shape start, with a documented waiver path. Deferred, pending PO confirmation.
- Gates G1 and G2 are PO moments, so an unattended run can never test them (three attempts failed). Live gate proof needs an interactive session with the PO present. Deferred, pending PO confirmation.
