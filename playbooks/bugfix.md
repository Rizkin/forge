# Bug fix

Every shipped line traces to runtime evidence. No G2 unless the fix changes a public contract (function/API others call, DB schema/table, CLI flags, output/file format, config key); then stop for approval first. Redact secrets in everything you show (`<REDACTED>`).

1. **Feedback loop first** (this is the skill). Build one command that goes red on this exact symptom, is deterministic, fast, and runnable unattended. In order of preference: failing test at a real seam; curl/HTTP script; CLI with fixture and diff; headless browser script; replayed captured trace; throwaway harness; property/fuzz loop; `git bisect run` harness; old-vs-new differential; human-in-the-loop script (`bin/hitl-loop.template.sh`) as last resort. Non-deterministic: raise the reproduction rate (loop 100x, stress, narrow timing) until debuggable. Cannot build one: stop, list what you tried, ask for environment access, a redacted artifact, or permission for temporary instrumentation. No theorising without a loop.
2. **Reproduce yourself**, confirm it is the user's symptom, then **minimise**: cut inputs, callers, config one at a time until every remaining element is load-bearing.
3. **Hypotheses**: 3-5 ranked, each falsifiable ("if X is the cause, changing Y makes it vanish"). Show the ranked list to the user, then proceed on your ranking (they may interrupt).
4. **Instrument**: one variable at a time, a probe per prediction, debugger over logs, tag every debug log `[DEBUG-xxxx]`. Binary-search the cause. Perf regressions: baseline measurement first, then bisect.
5. **Regression test lands before the fix**, at a correct seam (one that exercises the real call-site pattern). Watch it fail (prove any forced red by diffing against pristine), fix, watch it pass, rerun the original loop. No correct seam = that is itself a finding; report it as architecture debt.
6. **Cleanup**: grep out debug tags, delete throwaway code, state the confirmed hypothesis in the commit/PR.

Fix is built by a tier like any Task (forge picks the tier and reports it; no G2). Review: Opus judges, `bin/review` as in Stage 5. Then Stage 5 for PR and merge. Record a Task note in the vault for the fix (type: task, story: none).

If the same gate fails twice, stop and test the shared assumption (attack-the-premise).
