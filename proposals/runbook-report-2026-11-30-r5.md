# Runbook 5 report, 2026-11-30 (9ff0696..HEAD on feat/v2-upgrade)
## Commits (code; the rest are log, backlog and decision commits)
- c58d83d L04 lessons check (v2-fixes); a4f23bb merge of feat/v2-fixes (you approved); ed33417 checks-per-project-scope picked in
- c7ece83 lanes: a Task owning its reserved lane relaunches; 02c493b stack: old pid records adopted only when provably ours
- 952d58c C1 failure budget that halts; 2db100e C2 retry must state a change, escalate up one tier, one PO block
- 04641a3 C3 standup line (board Now section, lane log, telemetry show); 164dd1d C3 fix: cost and minutes crossings print
- 4a191b4 C1 fix: fall-through chains count toward the infra cap; a ralph takeover is not a second escalation
- 51e38b5 C2 fix: a scheduler-approved Fix retry sends its new statement, not the old one
## Tests
Green at every change: 1292 after the merge, 1325 C1, 1354 C2, 1376 C3, 1378, 1381, 1383 (one old skip in test_ui); live-config guard held. Fixes ran red first. C1-C3 were not run on ~/scratch/forge-testbed (every testbed command needed an approval nobody could give); proof is pytest on a scratch vault and state.
## Merge resolution
irreversible.py keeps v2-fixes' SQL/migration checks on the upgrade's one shell engine (a force push now reports git_not_allowlisted). runner_nodes.py takes the one shared retry and keeps the C11 change-request stop.
## Astra findings
- Merge: none. v2-fixes: 2 proven majors, fixed (c7ece83, 02c493b).
- C1: 2 unproven majors. The overnight log said "no majors" and skipped the fix; I reproduced both and fixed them (4a191b4).
- C2: 1 unproven major, same skip; reproduced and fixed (51e38b5).
- C3 round 1: 1 major, fixed (164dd1d). Round 2: 1 major (minutes crossing can be hidden), called SMALL, deferred in the backlog.
- No reviewer has seen 4a191b4 or 51e38b5 (none may run); they need your rerun.
## [budget] values: UNCALIBRATED placeholders (calibration needed an approval, not run)
[budget] max_attempts = 3, max_identical_errors = 2, max_tier_escalations = 1, max_infra_fallthroughs = 2, max_wall_minutes = 60, max_cost_usd = 6.0
[budget.tier4] max_attempts = 2, max_cost_usd = 3.0
## Live run (step8c-judge, vault evidence)
C4 FAIL (not reached), C5 FAIL (not reached), C7 FAIL, C8 FAIL: bin/priorart never ran. The brief and prior-art table are in the vault, but the gate is untested. An unmet precondition, not a found defect. C1-C3, C6, C9-C12 were outside the live run: not live-verified.
## Hard blockers still open
None in code. Open for proof: no gate evidence from the live run; C1-C3 never ran on the testbed.
## Decisions pending you
- C3 minutes-crossing major and C12 separate-clone miss (both SMALL, deferred); the C1, C2, C3 backlog minors; a chat ping at 100% (not built).
- Keep or revert my two unreviewed fixes (4a191b4, 51e38b5).
## Left before the merge into master (your ship steps)
1. Rerun review on 9ff0696..HEAD and the live run with vault write access (run the priorart check from G1-status.md); run bin/budget calibrate.
2. Merge feat/v2-upgrade into master. 3. Create the forge-stable tag on the merged master.
4. Add the [budget] lines above to ~/.config/forge/config.toml. 5. Update your usage guide (budgets, escalation block, Now section, G4, roles).
Also re-record any live-vault acceptance pack once.
