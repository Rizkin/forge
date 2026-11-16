# The local model improvement loop (`bin/llm-loop`)

The local route (`forgelib/local_llm.py`) answers Haiku's small text chores on `lfm3`. This loop makes those prompts better over time, with no prompt to the user. It never touches a gate, a review, a verifier, an escalation decision or the G3 scan: a guard test lists the only files that may mention the route.

```
bin/llm-loop tick                          # one pass; bin/lanes starts it about once a minute, detached
bin/llm-loop review --fast [--if-due]      # Haiku 5.5 reads the last 25 decisions
bin/llm-loop review --deep [--if-due]      # Opus 5.5 overhauls the prompts; also the History screen's button
bin/llm-loop status [--json]               # the same data as GET /api/llm
bin/llm-loop rollback CHORE [--to vN]      # also the History screen's button
bin/llm-loop eval CHORE [--version vN]     # score a version on the test set (needs Ollama)
```

**Decisions.** One row per call that reached the local model, in `$FORGE_STATE_DIR/local_llm/decisions.jsonl` (mode 600, redacted, last 5,000 rows, `seq` numbers from `counter.json` so rotation does not reset the count). It holds content, so it is never an event and never shipped; only the review jobs and the Local model panel read it.

**Versions.** `$FORGE_STATE_DIR/local_llm/prompts/<chore>/v<N>.json` (prompt, schema, at most 6 examples, parent, source `fast|deep|manual|seed`, status, scores) and `active.json`. v1 is `templates/local_llm/<chore>.json`. Nothing here edits a Forge file.

**Test sets.** `templates/local_llm/evals/<chore>.jsonl` (Forge's own, never dropped) plus a run-time pool in `$FORGE_STATE_DIR/local_llm/evals/`, fed only from decisions whose `truth` came from code or an Opus verdict, never from Haiku. Capped at 200 cases per chore. A case is `{"input", "expect", "match": "exact|enum|parse|rule"}`; the chore's own check must also pass.

**Promotion.** A candidate scores every case through `lfm3` (thinking off). It goes live only if its score is at least the active version's and it passes every case the active version passes. An Opus candidate then runs in shadow: each of the chore's next 50 decisions is replayed through it (the live answer is still the one used) and it is promoted only if its check-pass rate is not lower. While a shadow runs, fast reviews leave that chore alone.

**Triggers.** Fast: the decision counter crosses a multiple of 25. Deep: a multiple of 1,000, on demand, or early when a chore fails its check on more than 20% of its last 100 decisions (and at least 100 decisions since the last deep review).

**Rollback.** Automatic when a promoted version's first 50 live decisions pass more than 10 points less often than its predecessor's last 50. By hand through the CLI or the panel (single click, logged in the UI's activity log). A rolled-back version is never promoted again.

**Quota.** If `claude` fails or the quota is out, the review is marked pending (one per kind) and retried after 900 s, then every 3,600 s. Chores keep using the active version.

**Proposals.** Opus's harness recommendations (changes to `local_llm.py`, wiring, new chores, the model) go to `$FORGE_STATE_DIR/proposals/local-llm-<ts>.md` and show in the panel. They are applied only through a normal, reviewed Forge change.

**Privacy.** Reviews send redacted decision inputs and outputs to Haiku or Opus through the subscription `claude` CLI: the same content Haiku saw when it did these chores itself. Nothing goes to another service. The panel's data (`GET /api/llm`) carries counts, rates, version numbers and review reasons, never a logged prompt or answer.
