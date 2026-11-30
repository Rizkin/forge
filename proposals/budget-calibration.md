# Failure budget calibration (Phase 1, PO decision 7)

**Status: not produced. The defaults stay UNCALIBRATED.**

## What happened

The report needs per-tier medians and p90s from the usage ledgers in `forge-runbook-2026-11-30e/usage-snapshot`. The reader is built and tested
code: `forgelib/budget.calibrate(root)`, run as `bin/budget calibrate <usage dir>`. Running it needed an approval the unattended session could not
give, and it was not run another way. No number below was computed or estimated.

## What the report will hold, once run

Per tier (the tier of a Task's last builder row): Tasks, done and not done, and for done Tasks the median and p90 of attempts, fall-throughs,
active minutes and API-equivalent cost (ledger rows only; the displayed `cost_usd` also counts transcripts).

`done` is a proxy, because the Task note's status is not in the ledger and the live vault is unreadable here: `meta.json` has `ended` and the last
builder row passed. Say so in the report; the PO can replace it with the real status.

## Rule applied

- 10 or more done Tasks: set `DEFAULTS` in `bin/forgelib/budget.py` to the p90 of the done Tasks, rounded up, and set `CALIBRATION = "calibrated"`.
- Fewer than 10 (or unknown, as now): keep the design's placeholders, marked `UNCALIBRATED` (`budget.CALIBRATION`, README "Failure budget").

## To finish

1. `python3 bin/budget calibrate /home/rizwa/forge-runbook-2026-11-30e/usage-snapshot` (read-only; prints JSON).
2. Put the per-tier table in this file; apply the rule above.
