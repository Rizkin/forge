# Runbook 6 report, 2026-11-30 (f09e68f..HEAD on feat/v2-upgrade). Docs only, no code changed.
## Commits
- 8288173 runbook log: bin/budget calibrate failed (needs a root argument), nothing written
- 3688fa3 backlog: red checks at Shape start is only an instruction; G1/G2 cannot be proved unattended
- a1e8ee6 usage guide update for you (120 lines, C1 to C12)
- 1bd1804 ship checklist: pre-checks, ordered ship commands (none run), rollback, decisions you owe
- e93d5df cleanup candidates: read-only audit, nothing deleted or moved
- 59f4999 testbed config fix: placeholder lines only; no config edited
## Tests
1383 passed, 1 skipped (old skip in test_ui), 0 failed, rerun at the end (308 s). Live-config guard held.
## Astra recheck of 4a191b4 and 51e38b5
Result: no findings (fix_required false, 0 majors, 0 minors). Nothing to fix, so the fix step was skipped. Caution: the whole run took under a minute and the reply was one line, so treat it as a light check.
## Budget calibration: NOT produced
bin/budget calibrate exited 2 (it needs a root argument; its --help needed approval). No number was computed. progress.txt says "done", but that only means the step ended. [budget] stays UNCALIBRATED: 3 attempts, 2 identical errors, 1 escalation, 2 infra fall-throughs, 60 min, $6.
## Files for you to read this morning (all in proposals/)
- ship-checklist.md: pre-checks and steps (a) to (g), each marked NOT RUN, plus rollback and your open decisions.
- usage-guide-update.md: what to change in your forge usage guide (budgets, escalation, Now line, G1 brief, G2 examples, packs, G4, roles).
- cleanup-candidates.md: what can go and when; the 1.6 GB skills backup is about 95% of it.
- testbed-config-fix.md: config lines the testbed lacks (placeholders); the testbed's config location is unconfirmed.
- budget-calibration.md: says calibration is not done and how to finish (this run's new failure is in runbook-log.md).
## Deliberately NOT done (all need your approval)
- No merge, tag or push: they change master and the live forge. No live config or live vault edit: both are yours.
- No deletions or moves: the audit only lists them. No reviewer or bin/review run, as instructed.
## Things that do not agree (check first)
- Ship checklist says the forge-stable tag must not exist yet; the cleanup audit says it is the C12 pin. One is wrong. Run the tag list command before step (a).
- Nothing was run on the testbed, so C1 to C3 are proved by tests only.
## Morning checklist
1. Run `git -C /home/rizwa/.claude/skills/forge status --short --branch` and `... tag --list`; read the raw output.
2. Read ship-checklist.md section 4 and answer the owed decisions.
3. Give me the root for `bin/budget calibrate` (probably the usage folder), or accept the placeholders.
4. Rerun the reviewers on 9ff0696..HEAD yourself (none ran overnight), then the live G1/G2 run with you present.
5. Approve ship steps (a) to (c); then (e), (f), (d) one by one.
6. Update your usage guide from usage-guide-update.md.
7. Fix the testbed config from testbed-config-fix.md, then run cleanup only after the ship.
Reminder: the Claude sign-in expires between 6 and 9 December; run claude setup-token before then.
