# Runbook report, 2026-11-30 overnight (runbook 2: e1f986c..HEAD on feat/v2-upgrade)

## Commits
- d893b95 C10: outcome review; bin/outcome due lists a past-due Epic, check accepts the recorded verdict, board query completed
- 4d20552 log: C10 recorded
- 657e37f log: check-c10 died after one line, nothing to fix
- 069caf1 log: C6 build failed twice (429, then a silent no-op); C6 not built, you re-dispatch
- c76e8d3 log: check-c6 died after one line; C12 built from the runbook instruction plus the readable proposal
- 4911bcf C12 part 1: FORGE_SECRETS and FORGE_PREFLIGHT_TEST keep scripted runs off the live secrets file
- 6f8f073 log: C12 part 1 recorded
- 87fbd34 C12 part 2: skill commands resolve bin/ from their own folder; transcript ROOT reads FORGE_TRANSCRIPTS
- ede4993 log: C12 part 2 recorded
- 9871edf C12 part 3: live-forge-pinned guard; passes only on a clean copy at the tagged commit, fails closed otherwise
- 55dedd1 log: C12 part 3 recorded
- a99b390 backlog: Astra's annotated-tag major deferred as small, pending your confirmation
- 3503bed report: final overnight runbook report; board date major stays open hard with its fix, tag major deferred small
- a2625d8 C10 fix: board query reads a Dataview date object as plain YYYY-MM-DD (toISODate); the node stub feeds a real date object and caught the old query failing (Astra round-1 HARD major)
- 47fdc33 runbook log: C10 board date major fixed; re-review left to the PO's morning rerun

## Tests
The suite ran once per change and stayed green all night: 1185 at C10, then 1192, 1196 and 1201 as the three C12 parts landed, 1201 again for the backlog change, the report and the board-date fix; always the one pre-existing skip (test_ui), and the live-config guard passed every run. For the board-date fix the stub change was run red first: both BoardQuery tests failed on the old query with a recorded review still on the reminder list, then passed after the query fix in the same suite run as the commit.

## Read-only checkers
check-c10, check-c6 and check-c12 each died after one opening line: no findings and no all-clear, so each counts as not run, there was nothing to fix, and all three need a rerun from you in the morning.

## Astra findings
Round 1 over this range found two majors; the earlier review of ae681d0..e1f986c (C8, C11, C9) found none, and its minors are already in the backlog.
- Board date (templates/board.md) - HARD, fixed in a2625d8: real Dataview turned an unquoted reviewed_on into a date object, so a correctly recorded review never cleared the board reminder. The test stub now feeds a real date object (the red run showed Epic-done still listed as due), and the query reads it as plain YYYY-MM-DD (toISODate) while still accepting a plain string. template_version stays 3 — see the pending row in overnight-decisions.md.
- Annotated tag (bin/forgelib/checks.py) - SMALL, deferred to the backlog (a99b390): an annotated forge-stable tag makes the pin guard report false drift on a clean pinned copy. One-line fix when you confirm: resolve refs/tags/forge-stable^{commit}.
The fix step after round 1 died after one line and made no fixes, so both majors were still open at triage; round 2 was skipped and review happens after this session, per your instruction. The board-date major was fixed after the report by the follow-up session (a2625d8); no reviewer ran overnight, so its re-review is your morning rerun.

## Live run
The fresh tester died after one line, so no gate ran; the judge marked C4, C5, C7 and C8 all FAIL for having nothing to judge. Every change's live verdict is "not run"; the session needs a real rerun in the morning.

## Hard blockers still open
1. ~~The C10 board date major above~~ Fixed in a2625d8 after this report was first written; its re-review is your morning rerun.
2. C6 was never built: two failed builds; re-dispatch once the spec is readable, and after 14:37 if you reuse the Claude path.
3. The live run was never exercised, so nothing is live-verified yet.

## Pending your confirmation
The nine rows marked "Pending PO confirmation" in proposals/overnight-decisions.md (the C10 record shape and flags, the C6 stop, both dead-checker reruns, the C12 build, the forge-stable tag creation, and the new template_version-stays-3 row from the board-date fix), plus this report's hard/small calls on the two Astra majors — the board-date HARD major is now fixed (a2625d8), the tag major stays deferred small.

## Runbook 3 (3503bed..HEAD; Astra round 2 was the last review round)

- b85837b report: board-date HARD major already fixed (a2625d8); template_version stays 3, pending you
- 593f58f C6: Story-level acceptance (bin/acceptance + forgelib), built by Command Code, verified by OpenCode; 25 new tests
- 21fd9ca log: C6 recorded; Astra review pending
- de62def decisions: C6 visible-cap counting, Stage 6 G4 wiring and FAIL handling, pending you; the spec stayed unreadable to the verifier
- 9bc1f6e backlog: C6 minors — the name guard is not authentication, a second hand-crafted pack would go stale, the G4 hook is a code follow-up
- 4ecddda log: check-c10's two majors not reproduced at HEAD (a2625d8 already carries the fix; the findings were for .runbook/diff-c10.patch)
- d6ed944 C6 fix (check-c6 major): record hashes the bytes it read; an edit or delete between the read and the write raises GuardConflict
- 424eb4f log: check-c6 major fixed
- f6e9dd4 C12 fix (check-c12 major 2): the pin guard peels annotated tags (^{commit}); red annotated-tag test
- 8a27258 decisions: the annotated-tag major fixed, promoted from the deferred-small row, pending you
- bf8f87c C12 fix (check-c12 major 1): the pin guard fails closed once the forge-stable tag exists — a check may escalate itself to required
- b29cfac decisions: tag-existence keying instead of the checker's target-repo keying, pending you
- 283097e backlog: the round-2 stage-order major deferred as small, pending you
- 27b2612 decisions: round-2 stale-pack major called HARD and left open with its fix; stage-order called SMALL, pending you
- this report

Tests: green at every recorded run — 1226 at C6, 1228 after the record fix, 1229 after the tag-peel fix, 1232 after the fail-closed fix, and 1232 again for tonight's backlog, decisions and report rows; always the one pre-existing skip (test_ui) and the live-config guard clean.

Checkers (all three produced real reports this time): check-c10's two majors were already fixed at HEAD, reproduction green, nothing to do; check-c6's major (record's guard compared the file to itself) fixed in d6ed944 with two red-first tests; check-c12's two majors fixed in f6e9dd4 and bf8f87c, the fail-open fix keyed on the tag existing rather than the checker's target-repo test — recorded pending you.

Astra round 2: two majors, both still open — the step7a fix session had no write permission, so its ready patch never landed. The stale-pack major (an old PASS pack keeps passing after a Story gains a Task or its example wording is edited) is HARD and stays open: bind each pack to digests of the approved examples' text and each Task's revision inside the pack sentinels and refuse on mismatch — the red-first patch is written out in the runbook folder's step7a-fix-build.txt, and your call is needed on one-time re-records of existing packs.
The stage-order major (the C6 paragraph precedes the step that records the last Task done) is SMALL and deferred to the backlog: merge-safety.md sets the Task done at the merge, the refusal fails closed and names the undone Task, and Stage 6's G4 re-runs the check before sign-off, so nothing releases unverified.

Live run: it ran this time. Judge verdicts C4 PASS, C5 PASS, C7 PASS, C8 PASS — all on the transcript, because the tester's session refused vault writes and nothing was persisted; on the vault alone C7 and C8 would fail, and bin/priorart check was never exercised. C6, C9, C10, C11 and C12 were outside the live run's scope.

Hard blockers still open: the stale-pack major above (fix ready, awaiting your confirmation); the live verdicts are transcript-only, so vault-side evidence for C4-C8 waits for a rerun that persists; and ~/forge-upgrade-prompt.md stayed unreadable to every overnight session, so the C6 and C12 builds were never cross-checked against the spec.

Pending your confirmation: the fifteen rows already marked pending in proposals/overnight-decisions.md (C10's record shape, flags and template_version; the dead-checker and C6 stop/build/verify calls; the C12 build, tag and fail-open calls) plus the two new round-2 triage rows (stale-pack HARD, stage-order SMALL).

## Runbook 4 (1614483..HEAD)

Commits:
- 2980c6a decisions: you confirmed the pending rows
- cdbd63e C6: each acceptance pack is bound to its examples and Tasks; a stale pack is refused (the HARD stale-pack major, fixed)
- 0ea6e50 C6: the flow-check paragraph now follows the step that records the last Task done (stage-order major, fixed)
- 7d86997 C12: the pin refusal now gives the exact command to move the forge-stable tag (your condition)
- cc8c7fc log and backlog: both C6 majors fixed; no existing pack to re-record
- d64129e log: C6 and C12 compared with the spec
- dac6ece C12: when the target is forge itself, preflight refuses instead of warning
- 392adc3 backlog: Astra's last finding (a separate clone of forge is missed) called SMALL, deferred
Tests: 1241, 1242, 1246 and 1252 passed after the fixes (one old skip in test_ui); the live-config guard was clean every run. The fixes were run red first. This report and the log rows change no code.

Spec check (spec.md was readable this time): C6 met on all 8 points. C12's proof ("target repo is forge: use the pinned copy or refuse") was NOT met before dac6ece and is met after. "Sets it up" is not built; the spec allows "or refuses", and creating the tag is your call.

Focused Astra check (2980c6a..HEAD): one finding, labelled major but with no evidence given: targets_forge() misses a separate git clone of forge (worktrees are caught). I called it SMALL: a clone has its own files, so a Task cannot break the running copy. It is in the backlog, deferred, pending you. No fix was made and no second round ran.

Live run (step7-judge, vault evidence): C4, C5, C7, C8 all FAIL. The tester could not write to the vault and stopped, so no Epic, prior-art note or Task exists and bin/priorart never ran; the only vault file is an old, different Epic. Runbook 3 passed them on the chat transcript alone; this vault check does not. C6, C9, C10, C11 and C12 were outside the live run.

Hard blockers still open:
1. Nothing in the code is open: the stale-pack and stage-order majors are fixed.
2. The live run has no vault proof for C4-C8; it needs a rerun with write access to vault/Forge/csv-summary/ in the testbed.

Pending you: the separate-clone call (SMALL, deferred); the forge-stable tag, to create on merged master at ship time; re-record any acceptance pack in the live vault once (none exist in the testbed); the small tag-hint and binding notes in the backlog; the live-run rerun above; no reviewer saw the fixes after the focused check.
