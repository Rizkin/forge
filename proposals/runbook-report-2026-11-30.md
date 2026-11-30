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

## Tests
The suite ran once per change and stayed green all night: 1185 at C10, then 1192, 1196 and 1201 as the three C12 parts landed, 1201 again for the backlog change and this report; always the one pre-existing skip (test_ui), and the live-config guard passed every run.

## Read-only checkers
check-c10, check-c6 and check-c12 each died after one opening line: no findings and no all-clear, so each counts as not run, there was nothing to fix, and all three need a rerun from you in the morning.

## Astra findings
Round 1 over this range found two majors; the earlier review of ae681d0..e1f986c (C8, C11, C9) found none, and its minors are already in the backlog.
- Board date (templates/board.md) - HARD, still open: real Dataview turns an unquoted reviewed_on date into a date object, so a correctly recorded review never clears the board reminder. Recommended fix: read the date as plain YYYY-MM-DD first (toISODate), and make the test stub feed a real date object so the test catches this.
- Annotated tag (bin/forgelib/checks.py) - SMALL, deferred to the backlog (a99b390): an annotated forge-stable tag makes the pin guard report false drift on a clean pinned copy. One-line fix when you confirm: resolve refs/tags/forge-stable^{commit}.
The fix step after round 1 died after one line and made no fixes, so both majors were still open at triage; round 2 was skipped and review happens after this session, per your instruction.

## Live run
The fresh tester died after one line, so no gate ran; the judge marked C4, C5, C7 and C8 all FAIL for having nothing to judge. Every change's live verdict is "not run"; the session needs a real rerun in the morning.

## Hard blockers still open
1. The C10 board date major above: a recorded review never clears the reminder in the live vault.
2. C6 was never built: two failed builds; re-dispatch once the spec is readable, and after 14:37 if you reuse the Claude path.
3. The live run was never exercised, so nothing is live-verified yet.

## Pending your confirmation
The eight rows marked "Pending PO confirmation" in proposals/overnight-decisions.md (the C10 record shape and flags, the C6 stop, both dead-checker reruns, the C12 build and the forge-stable tag creation), plus this report's hard/small calls on the two Astra majors.
