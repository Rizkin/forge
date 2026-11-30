# forge

A personal Claude Code skillset: one workflow condensed from pstack (Lauren Tan, cursor/plugins), Matt Pocock's skills, and gstack (Garry Tan). It works with all three packs uninstalled. Provenance and licenses: `SOURCES.md`, `LICENSES/`.

## Entry points
Say what you want; the router `SKILL.md` picks:
1. **New project idea** → Shape → full lifecycle.
2. **Feature or refactor in an existing repo** → Specify & design → build.
3. **Bug fixing and debugging** → `playbooks/bugfix.md` (perf: `playbooks/perf.md`).
4. **Codebase health and retros** → `playbooks/health.md` (huge foggy efforts: `playbooks/map.md`).

Stages: 1 Shape · 2 Specify & design · 3 De-risk · 4 Build in slices · 5 Integrate & validate · 6 Release/operate/learn.

## Gates
- **HARD:** G1 go/no-go after Shape on a fixed brief (outcome, user and trigger, success measure, constraints, exclusions, top risks (1 to 3), appetite, review date) and a build / buy / adapt / reuse decision per capability, both accepted by `bin/priorart check`; G2 spec and tickets approved; G3 irreversible actions (deploy, data deletion, force-push, production writes); G4 delivery sign-off before a user-visible release (`accepted_by`, `accepted_on`, `waived` and a 3-line receipt in the Epic, accepted by `bin/signoff check`), which G3 for that release needs.
- **SOFT:** everything else; forge picks a default and flags it in the report. Bug fixes skip G2 unless a public contract changes. Outcome review (Stage 6, standing): on or after an Epic's brief review date the board shows `outcome review due` and the user records achieved / adjust / stop with findings classified defect / scope gap / design gap / wrong assumption (`bin/outcome due` / `check`); off per project with `[projects.<name>].outcome_review = false`. Story-level acceptance: when a Story's last Task is done the verifier runs every approved example across the Story (`bin/acceptance check`); a failing flow fails the Story (C6).

## Commands
`/forge-setup` (full checks and first-run walkthrough) · `/forge-sync` (upstream changes, one at a time) · `/forge-review` (reviewer panel on the current diff) · `/forge next <project> <task>` (cold-start the next ticket after `/clear`).
Symlinks: `~/.claude/skills/forge-setup` → `forge/commands/forge-setup`, and likewise for the other two.

## Models
Judgment: Opus. Status and vault writes: Haiku subagents. Build tiers: 1 Sonnet via `claude -p` (subscription login), 2 GLM through a separate Claude Code process on Z.ai, 3 opencode (Go) → Command Code (bubblewrap-sandboxed `--yolo`) → GLM. Reviewers: families other than the session's and the builder's, N=3 by default (`bin/review`). Details: `reference/tiers.md`.

## Roles and decision rights
| Role | In forge | Model | Owns | May change |
|---|---|---|---|---|
| Product owner | you | human | outcome, appetite, G1/G2/G3 calls | anything |
| Analyst | Shape and Specify (`stages/1-shape.md`, `2-specify.md`) | Opus | brief, Stories, acceptance examples (drafts) | drafts before G2 |
| Architect | Specify design, ADRs | Opus | design, schemas, public API (drafts) | drafts before G2 |
| Tech lead | the main session (or `bin/runner`) | Opus | slicing, tiers, routing, SOFT calls | Task notes and plans inside the approved spec |
| Builder | `bin/build` tiers 1-3, `bin/ralph` tier 4 | Sonnet, GLM, opencode, Command Code | the implementation | implementation only; anything else is a `CHANGE REQUEST:` |
| QA / verifier | `bin/review`, the verifier | other families; `roles.judgment` | findings, PASS/FAIL | nothing |
| Release | Stage 6 | Opus | the release plan | nothing irreversible without G3 |
| Security | `bin/review` (security holes are blockers), the secrets scan | other families | findings | nothing |

After G2, a change to user-visible behaviour, an acceptance example, a data schema or public API, the hosting tier or cost, or the appetite goes back to the product owner. The builder's prompt says so (`bin/forgelib/rights.py`). A builder reply that ends with `CHANGE REQUEST: ...` stops `bin/build` with exit 78, even if the tests pass. `bin/ralph` does not iterate or escalate on 78, and `bin/runner` makes it a hard stop with the Task blocked.

## Task runner (opt-in)
`bin/runner run --worktree DIR --project P --task T --brief FILE --check CMD --tier N` walks one Task through build, check, review, fix and verify with scripts instead of a session: `bin/build`, the check, `bin/review` (a delta re-review after each fix), `bin/build --phase fix`, then `claude -p` with tools off as verifier (`roles.judgment`, or `--verify haiku|none`). Exit codes and parsed JSON pick the next step; no model does. State is saved at every step in `~/.local/state/forge/runner/<project>/<task>/state.json`, so a runner killed mid-step (`kill -9`) resumes there with `bin/runner resume --project P --task T`, after killing the subprocess it left behind. The check must be able to run before any builder spend (a missing test tool is a stop, not a fix round). One runner per Task (a lock). `Ready` means the branch passed; the PR, CI, merge and Task note stay with stages 5 and 6, and stages 4 and 5 do not call it yet. Spans go to `trace.jsonl` beside the state (node names, exit codes, seconds; no content). Stdlib only: `bin/forgelib/runner.py`, tests in `tests/test_runner.py`.

## Config and secrets
- Config: `~/.config/forge/config.toml` (no secrets).
- Secrets: `~/.config/forge/secrets.env`, mode 600, `NAME=value` lines, sourced by your shell. forge reads names only, never prints, logs or writes values, and never sends `.env` or secrets files to a provider (secret scan is always on).
- Never uses `ANTHROPIC_API_KEY`; Claude calls use the subscription login.
- Checks on every run: `bin/checks` (fail closed; `bin/preflight` is the machine-only wrapper). Installs always ask first.
- forge auto-commits its own config.toml edits (recorded paths, project records, baseline decisions, price refreshes) only when config.toml had no uncommitted edits of yours; otherwise it leaves its change uncommitted and logs it to `~/.local/state/forge/errors.log`.

<!-- prerequisites:begin (generated by bin/checks --render-docs) -->
## Prerequisites
Generated from `reference/prerequisites.toml` (`bin/checks --render-docs`). Required items block every run; first-use items block a project's first run; optional items warn and forge routes around them — an optional check may escalate itself to required when its subject exists, and then it blocks.

- **Required:** `config`, `secrets-file`, `core-bins`, `forge-repo-clean`, `no-openrouter-routing`, `tier1-route`, `gh-auth`, `gh-push`, `ci-read`, `vault-path`, `vault-writable`, `vault-fence`
- **Required on a project's first use:** `remote`, `ci-workflow`, `no-tracked-secrets`, `tests-on-main`
- **Optional:** `live-forge-pinned`, `reviewer-openai`, `reviewer-kimi`, `reviewer-zai`, `reviewer-anthropic`, `tier2-zai`, `tier4-zai`, `tier3-opencode`, `tier3-command-code`, `bubblewrap`, `playwright`, `bun`, `skills-store`, `dataview`, `model-opus`, `local-llm`, `model-haiku`

Modes: `bin/checks` picks **full** on a project's first use (no `[projects.<name>]` or no `_checks.md`), else **quick** (under 10 s; live pings at most once per provider per 24 h, cached in `~/.local/state/forge/pings.json`). Results: `Forge/<project>/_checks.md`; fix steps: `Forge/_prerequisites.md`.
<!-- prerequisites:end -->

## Telemetry
Scripts, not models, record every model call a Task makes (builders, reviewers, verifier and orchestrator subagents from the session transcript, the Haiku lessons, and the check pings) to `~/.local/state/forge/usage/<project>/<task>.jsonl`. Tokens are exact where the tool reports them; otherwise they are estimated from characters/4 and marked `~`. Cost is API-equivalent USD at OpenRouter list prices: `bin/telemetry prices --refresh` fetches the whole model list in one call, keeps it at `~/.local/state/forge/openrouter-models.json`, and writes the mapped models into `[prices]` in config.toml (refreshed daily in the background; `[prices.override]` wins). Subscription routes cost you nothing extra; the $ shows what the same tokens would cost on the API.

The Task note gets frontmatter totals (`tokens_total`, `cost_usd`, `attempts`, `fix_rounds`, `fallthroughs`, `spend_warning`) and three folded callouts: Usage, Failures and iterations, Lessons. Over `[telemetry].spend_warn_usd` (default $0.50) the board card shows ⚠ and the amount; work never pauses. Roll-ups per Epic and project and the top 5 Tasks are Dataview queries on the board and dashboard. An attempt is one try by a role in a phase; a fallthrough chain (Kimi CLI quota → OpenRouter, or a Tier 3 tool → the next) shares its attempt, so `attempts` counts real tries. `bin/telemetry show --project P --task T` prints the totals in the terminal. Telemetry fails open: a broken ledger or price fetch is logged to `~/.local/state/forge/errors.log` and the Task carries on. It never goes into a project repo or a PR body.

### Failure budget

`bin/build` and `bin/ralph` count what a Task's builders did and **stop** the Task when a limit is reached (`forgelib/budget.py`; `gates.refusal` runs it after the fix-round cap, the pushed-doc check and G1). Limits, in `[budget]` of the forge config (a tier table such as `[budget.tier4]` overrides one tier; a typo or a value that is not a number above 0 refuses every run, because the check fails closed):

| setting | default | stops when |
|---|---|---|
| `max_attempts` | 3 (Tier 4: 2) | that many builder attempts are already spent |
| `max_identical_errors` | 2 | two attempts failed with the same error signature |
| `max_tier_escalations` | 1 | a run on a stronger tier would be a second escalation |
| `max_infra_fallthroughs` | 2 | that many quota, rate-limit or outage fall-throughs happened |
| `max_wall_minutes` | 60 | active minutes (idle gaps over 20 minutes do not count) reach the limit |
| `max_cost_usd` | 6.0 (Tier 4: 3.0) | ledger cost reaches the limit |

The defaults are **UNCALIBRATED** (the design's placeholders): `proposals/budget-calibration.md` says how to replace them with p90s once 10 Tasks are done. They apply with no `[budget]` section at all; to pin them, add to `~/.config/forge/config.toml`:

```toml
[budget]
max_attempts = 3
max_identical_errors = 2
max_tier_escalations = 1
max_infra_fallthroughs = 2
max_wall_minutes = 60
max_cost_usd = 6.0
```

Counting rules: one attempt is one (phase, attempt number) with a builder row; a fall-through chain, a resume and a whole `bin/ralph` chain are one attempt. Infra fall-throughs are counted apart and never use up an attempt. The Tier 2 takeover after `bin/ralph` is the tier escalation. The error signature is the failing test ids, the error type and the first message line of the `--check` output with timestamps, paths, addresses and ids removed, hashed to 16 hex characters. Cost counts ledger rows only (`cost_usd` in the note also counts session transcripts, so the two differ). One retry mechanism exists: the budget counts what `bin/build` already logs, including the runner's one retry of an incomplete builder; it adds none.

**Change before retry (C2).** A retry (a fix round, or an attempt after the first) must say what is different: `bin/build --changed "<text>"` (also `bin/ralph`). An empty or placeholder statement, or one an earlier attempt already used, is refused with `RETRY REFUSED` before any builder starts; the statement is kept on the ledger row (`changed`). `bin/runner` states each fix round and the turn-limit rerun itself. When the scheduler's escalation call (Opus, no tools) is asked what to do after a failure, it must give 2-3 ranked hypotheses, then `DECISION: retry|re-tier|split|re-spec|park`, `CAUSE: <one of the five> - <why>` and `CHANGE: <what is different>`. A reply without the hypotheses is unparseable and goes to the PO. `retry` needs a stated change (written to `<rundir>/changed`); `re-tier` goes one step UP to a strictly stronger tier (tier 1 allowed, only if `max_tier_escalations` and the cost ceiling still allow it, counted from the ledger). Every stop that needs the PO (a budget stop, a refused retry, split, re-spec, park, an unparseable or repeated diagnosis) uses one block: at most 10 lines with what was tried, the failing signature, the cause class from the fixed five with a justifying line, the five options and a recommendation; it is printed, written under `## Escalation` in the Task note (`status: blocked`, `needs_user: true`, `stop_reason: po-decision`) and recorded in `Forge/<project>/escalations/<id>.md`.

A stop sets the Task note to `status: blocked`, `needs_user: true`, `stop_reason: po-decision`, writes `## Escalation` (at most 10 lines: what was tried, the failing signature in words, a likely cause, five options split / re-scope / simplify / defer / kill, a recommendation) and prints it to stderr. The runner makes it a `hard_stop` gate in an orchestration run and a plain stop otherwise; the lane scheduler skips the Task. Each attempt ends with one `budget:` line on stderr, and the note carries `budget_used`, `last_error_signature`, `elapsed_min` and `last_event`. `bin/budget show --project P --task T` prints the same.

**Standup line (C3).** One plain line per active Task: id, stage, budget used, active minutes, the last event in words, and `BLOCKED: needs your decision` when a stop is waiting for you. It shows in three places: the top `## Now` section of `_board.md` (queries only; template_version 4, so `bin/telemetry views` upgrades an older board and leaves hand-edited current ones alone); the terminal, where `bin/build` prints it as a `standup:` line on the attempt that takes any budget (attempts, same error, tier escalations, infra fall-throughs, minutes, cost) past 50% or 100% (a jump past both says 100 once, a fall-through or `bin/ralph` chain crosses a line once), `bin/runner` copies it into the lane log, and the lane scheduler adds a `now <id>:` line per running Task to `lanes/_status.md`; and `bin/telemetry show --project P --task T`, which prints it before the totals. Under the scheduler "the terminal" is the lane log plus `_status.md`; a chat ping at 100% is not built (backlog).

## Vault tracking
Only under `<vault>/Forge/` (fence). Task frontmatter is the single source of truth; `_board.md` per project and `_dashboard.md` are Dataview queries only. Install Dataview yourself and enable "JavaScript queries" (optional: the notes read fine without it). forge does not commit the vault. See `reference/vault.md`.

## Sync and self-refinement
`/forge-sync` shallow-clones the three upstreams from GitHub, compares with `sources.lock.json`, and proposes condensed edits one at a time. Each applied edit is a commit in this repo. forge also proposes edits to itself from retros; you approve each.

## Layout
`SKILL.md` router · `stages/` · `playbooks/` · `reference/` · `commands/` · `bin/` (`checks`, `acceptance`, `priorart`, `telemetry`, `preflight`, `review`, `build`, `ci-gate`, `sync`, `forgelib/`, `watch-pr/` needs bun, `worktree-audit.sh`, `wizard-template.sh`) · `reference/prerequisites.toml` (check registry) · `templates/` · `sources.tsv` + `sources.lock.json` → `SOURCES.md`.
