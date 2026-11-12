# Proposal: pre-run checks + task telemetry (Phase 1, awaiting approval)

Rule: safety checks fail CLOSED; telemetry fails OPEN. Telemetry is written by scripts; only the lessons bullets come from a model (Haiku via `claude -p`, logged like any other call).

New files (Phase 2): `reference/prerequisites.toml` (registry), `bin/checks` (full | quick | auto), `bin/telemetry` (`log`, `transcript`, `prices`, `render`, `rollup`), `bin/forgelib/` (shared: secrets loading, secret scan from `bin/review`, ledger append, price lookup). `bin/preflight` becomes `bin/checks --mode quick --machine-only`. `bin/build` and `bin/review` call `forgelib.ledger.log(...)` after each model call.

---

## a) Prerequisites registry

`reference/prerequisites.toml`. One `[[check]]` per item:

```toml
[[check]]
id = "tier1-route"
category = "machine"          # machine | provider | project | vault
level = "required"            # required (blocks) | optional (warns) | first-use (required on a project's first use)
for = "Tier 1 builder, anthropic reviewer, Haiku lessons, Opus/Haiku availability pings"
how = "ping"                  # exists | ping | command
run = "claude -p 'Reply with exactly: OK' --output-format json --model haiku --tools ''  (env: only CLAUDE_CODE_OAUTH_TOKEN; ANTHROPIC_* and ZAI_* stripped)"
key_vars = ["CLAUDE_CODE_OAUTH_TOKEN"]
quick = "key exists + ping cache < 24h (stale or cached FAIL: ping now)"
fix = [
  "Run `claude setup-token` in a normal terminal and copy the token it prints.",
  "Add `CLAUDE_CODE_OAUTH_TOKEN=<token>` to ~/.config/forge/secrets.env in an editor (not in chat).",
  "Re-run `/forge-setup`.",
]
```

| id | category | level | how | quick-mode check |
|---|---|---|---|---|
| config | machine | required | command: config.toml parses, `[vault]` `[roles]` present | yes |
| secrets-file | machine | required | exists, mode 600 | yes |
| core-bins | machine | required | exists: git, python3, claude | yes |
| tier1-route | provider | required | ping `claude -p` (OAuth token only) | key + cache |
| gh-auth | machine | required | command `gh auth status` | yes |
| gh-push | project | required | REST `gh api repos/O/R` → `.permissions.push == true` (not GraphQL) | yes |
| ci-read | project | required | REST `gh api repos/O/R/actions/runs?per_page=1` → 200 | yes |
| vault-path | vault | required | exists: `<vault>/Forge/` | yes |
| vault-writable | vault | required | command: create and delete `Forge/.forge-write-probe` | yes |
| vault-fence | vault | required | command: `forge_dir == "Forge"`, realpath of Forge is inside realpath of the vault (no symlink escape), fence string in config | yes |
| remote | project | first-use | command: `origin` is a github.com URL | no |
| ci-workflow | project | first-use | REST `actions/workflows` → `total_count > 0` | no |
| no-tracked-secrets | project | first-use | command: `git ls-files` against the secret-file patterns + tracked-content scan with the `bin/review` secret patterns | no |
| tests-on-main | project | first-use | command: project `test_cmd` in a temporary worktree of `origin/main` | no |
| reviewer-openai | provider | optional | ping `codex exec --json` | key/login + cache |
| reviewer-kimi | provider | optional | ping `kimi -p --output-format stream-json` | bin + cache |
| reviewer-kimi-fallback | provider | optional | ping OpenRouter `moonshotai/kimi-k3`, max_tokens 1 | key + cache |
| reviewer-zai | provider | optional | ping Z.ai `/v1/messages`, max_tokens 1 | key + cache |
| reviewer-anthropic | provider | optional | shares the tier1-route ping with `--model opus` | key + cache |
| tier2-zai | provider | optional | ping `claude -p` on Z.ai (`~/.claude-zai`) | key + dir + cache |
| tier3-opencode | provider | optional | ping `opencode run --format json -m opencode-go/...` | bin path from config (no login shell) + cache |
| tier3-command-code | provider | optional | ping `cmd -p --output-format json` inside bwrap | bin + key + cache |
| bubblewrap | machine | optional | command: the existing `bwrap ... /usr/bin/true` probe | yes |
| playwright | machine | optional | exists | yes |
| dataview | vault | optional | exists: `.obsidian/plugins/dataview` (the only `.obsidian` read) | yes |
| model-opus | provider | optional | ping `claude -p --model opus` (judgment) | cache |
| model-haiku | provider | optional | ping `claude -p --model haiku` (notes, lessons) | cache |
| bun | machine | optional | exists (watch-pr) | yes |

`bin/checks --render-docs` generates both `Forge/_prerequisites.md` and the README "Prerequisites" section (between `<!-- prerequisites:begin -->` and `<!-- prerequisites:end -->` markers) from this file. A test fails if either is out of date.

### Generated `Forge/_prerequisites.md` (excerpt)

```markdown
---
type: prerequisites
generated_from: reference/prerequisites.toml
generated_at: 2026-11-12T09:14:03Z
---
# Forge prerequisites
Generated. Do not edit; change `reference/prerequisites.toml` instead.

## Required (forge blocks until these pass)
| Check | Category | For | How checked |
|---|---|---|---|
| tier1-route | provider | Tier 1 builder, anthropic reviewer, lessons | live ping, cached 24h |
| gh-push | project | open PRs, merge | REST permissions.push |
| ci-read | project | merge gate (bin/ci-gate) | REST actions/runs |
| vault-fence | vault | all tracking | realpath inside vault, forge_dir = Forge |
| ... | | | |

## Required on a project's first use
| no-tracked-secrets | project | every review sends diffs to providers | git ls-files + content scan |
| tests-on-main | project | red-before-green needs a known baseline | test_cmd on origin/main |
| ... |

## Optional (forge warns and routes around)
| reviewer-kimi | provider | reviewer family kimi | live ping, cached 24h |
| ... |

## How to fix
### tier1-route
1. Run `claude setup-token` in a normal terminal and copy the token it prints.
2. Add `CLAUDE_CODE_OAUTH_TOKEN=<token>` to ~/.config/forge/secrets.env in an editor (not in chat).
3. Re-run `/forge-setup`.
### ...
```

### Modes
- **auto (default):** FULL if the project has no `[projects.<name>]` in config.toml, or `Forge/<project>/_checks.md` is absent. Otherwise QUICK.
- **FULL:** every check, then a walkthrough of each unmet item, one at a time: explain it, show the fix steps, wait, re-check, move on. Required items block. On pass it writes `[projects.<name>]` (remote, test_cmd, baseline, first_checked).
- **QUICK:** key existence, tools on PATH, gh auth, gh push, vault writable, CI read, ping cache. Pings never run synchronously except a stale or failed required one (tier1-route). Stale optional pings refresh in a detached background process, and the result is used on the next run.
- **Ping cache:** `~/.local/state/forge/pings.json` holds `{provider: {ts, ok, model, latency_ms, detail}}`, with detail redacted. At most one ping per provider per 24h; a cached FAIL is retried at most once per hour. Ping tokens go into the ledger under `usage/_checks/pings-YYYY-MM-DD.jsonl`.

### First-use outcomes
- **No CI workflow:** blocks. Explains that `bin/ci-gate` refuses any merge without a completed successful run for the SHA, then offers a minimal `.github/workflows/ci.yml` (checkout, set up the language, run `test_cmd`) as a normal small PR. It is only opened after your OK.
- **Tracked secret:** blocks. Walkthrough, one step at a time:
  1. `git rm --cached <file>`.
  2. Add it to `.gitignore`.
  3. Commit through a small PR.
  4. For each key name found (names only), rotate it at the provider, update secrets.env, confirm.
  5. Note that the key stays in git history: rotation is the real fix, and a history rewrite is G3.
- **Tests red on main:** asks once: (A) fix main first, as a bug-fix Task, or (B) record the failing test IDs as the baseline in `_checks.md` and in `[projects.<name>].baseline_failures`, then continue. The verifier then judges red-before-green against the baseline: new failures fail, baseline failures may stay red, and a baseline test going green is noted.

---

## b) Sample `Forge/forge-selftest/_checks.md`

### Full mode, 2 failures

```markdown
---
type: checks
project: forge-selftest
checked_at: 2026-11-12T09:14:03Z
mode: full
status: red
blocking_count: 1
warning_count: 1
---
# forge-selftest checks
Latest run only (overwritten each run). Fix steps: [[_prerequisites]].

| check | category | level | result | detail | fix hint |
|---|---|---|---|---|---|
| config | machine | required | ✅ pass | parses | |
| secrets-file | machine | required | ✅ pass | mode 600 | |
| core-bins | machine | required | ✅ pass | git, python3, claude 2.1.317 | |
| tier1-route | provider | required | ✅ pass | ping 4.2s (live) | |
| gh-auth | machine | required | ✅ pass | Rizkin | |
| gh-push | project | required | ✅ pass | permissions.push | |
| ci-read | project | required | ✅ pass | last run 2026-11-11 success | |
| vault-path / writable / fence | vault | required | ✅ pass | Forge inside vault | |
| remote | project | first-use | ✅ pass | github.com/Rizkin/forge-selftest | |
| ci-workflow | project | first-use | ✅ pass | 1 workflow | |
| no-tracked-secrets | project | first-use | ⛔ FAIL | `.env` tracked; names: OPENAI_API_KEY | untrack, .gitignore, rotate OPENAI_API_KEY |
| tests-on-main | project | first-use | ✅ pass | `pytest -q`: 4 passed | |
| reviewer-openai | provider | optional | ✅ pass | gpt-6.1-sol, 8.2s | |
| reviewer-kimi | provider | optional | ⚠ warn | quota exhausted, resets next cycle | OpenRouter fallback active (pay-per-use) |
| reviewer-kimi-fallback | provider | optional | ✅ pass | 1.0s | |
| reviewer-zai | provider | optional | ✅ pass | 1.2s | |
| tier2-zai | provider | optional | ✅ pass | 3.9s | |
| tier3-opencode | provider | optional | ✅ pass | 6.8s | |
| tier3-command-code | provider | optional | ✅ pass | bwrap ok, 4.1s | |
| dataview | vault | optional | ✅ pass | installed | |
| playwright | machine | optional | ⚠ skip | not installed | installed on demand |
| model-opus / model-haiku | provider | optional | ✅ pass | both answered | |

## Configured models
| role | model | route | auth | billing | last live ping |
|---|---|---|---|---|---|
| judgment | claude-opus-5-5 | main session / Task subagents | claude.ai subscription login | subscription | 2026-11-12 09:13 ✅ |
| notes, lessons | claude-haiku-5-5 | CLI `claude -p --model haiku` | CLAUDE_CODE_OAUTH_TOKEN | subscription | 2026-11-12 09:13 ✅ |
| build tier 1 | claude-sonnet-5-5 | CLI `claude -p` | CLAUDE_CODE_OAUTH_TOKEN | subscription | 2026-11-12 09:13 ✅ |
| build tier 2 | glm-5.3 (served_model) | CLI `claude -p` → api.z.ai/api/anthropic | ZAI_API_TOKEN → ANTHROPIC_AUTH_TOKEN | subscription (GLM Coding Plan) | 2026-11-12 09:13 ✅ |
| build tier 3a | opencode-go/deepseek-v4.1-flash | CLI `opencode run` | OPENCODE_API_TOKEN → OPENCODE_API_KEY | subscription (Go) | 2026-11-12 09:13 ✅ |
| build tier 3b | deepseek/deepseek-v4.1-flash | CLI `cmd -p` in bwrap | CC_API_TOKEN → COMMAND_CODE_API_KEY | credits (unverified) | 2026-11-12 09:13 ✅ |
| reviewer openai | gpt-6.1-sol | CLI `codex exec` | codex login (~/.codex/auth.json) | subscription if ChatGPT login, else pay-per-use | 2026-11-12 09:13 ✅ |
| reviewer kimi | kimi-code/kimi-for-coding | CLI `kimi -p` | OAuth login (~/.kimi-code) | subscription | 2026-11-12 09:13 ⚠ quota |
| reviewer kimi fallback | moonshotai/kimi-k3 | HTTP OpenRouter chat/completions | OPENROUTER_API_KEY | pay-per-use | 2026-11-12 09:13 ✅ |
| reviewer zai | glm-5.3 | HTTP Z.ai /v1/messages | ZAI_API_TOKEN | subscription (GLM Coding Plan) | 2026-11-12 09:13 ✅ |
| reviewer anthropic | claude-opus-5-5 | CLI `claude -p --model opus` | CLAUDE_CODE_OAUTH_TOKEN | subscription | 2026-11-12 09:13 ✅ |
```

The walkthrough then starts on `no-tracked-secrets`, the only blocker.

### Quick mode (a later run)

```markdown
---
type: checks
project: forge-selftest
checked_at: 2026-11-12T14:02:41Z
mode: quick
status: amber
blocking_count: 0
warning_count: 1
---
# forge-selftest checks
| check | category | level | result | detail | fix hint |
|---|---|---|---|---|---|
| config, secrets-file, core-bins | machine | required | ✅ pass | | |
| tier1-route | provider | required | ✅ pass | key set; ping cached 4h49m ago | |
| gh-auth, gh-push, ci-read | machine/project | required | ✅ pass | REST 0.6s | |
| vault-writable, vault-fence | vault | required | ✅ pass | | |
| reviewer-kimi | provider | optional | ⚠ warn | cached quota failure 4h49m ago; re-pinging in background | fallback active |
| other providers | provider | optional | ✅ pass | keys set; pings cached < 24h | |
| quick total | | | | 2.7s | |

## Configured models
(same table; "last live ping" shows the cached times)
```

`status`: red if any required check fails, amber if only optional ones do, green otherwise. `Forge/_dashboard.md` gets columns Checks (🟢/🟠/🔴) and Last checked, read from each `_checks.md` frontmatter.

---

## c) Token reporting per route (probed today with a "Reply with exactly: OK" call)

| route | used for | exact? | source | cache tokens | cost reported | Phase 2 change |
|---|---|---|---|---|---|---|
| `claude -p` (OAuth) | tier 1, anthropic reviewer, lessons, pings | exact | `--output-format json` → `usage`, `modelUsage.<model>`, `total_cost_usd` | read + write | yes (list) | build: switch `text` → `stream-json --verbose`, relay assistant text, keep the final `result` event |
| `claude -p` on Z.ai | tier 2 | exact tokens; **model and cost are wrong** | same JSON, but `modelUsage` names Claude models (an earlier GLM run reported `claude-opus-5-5`) and prices them at Claude rates | read + write | ignore | model = `served_model` from config; price from `[prices]` |
| `codex exec --json` | openai reviewer | exact | `usage.{input_tokens, cached_input_tokens, output_tokens, reasoning_output_tokens}` | read | no | review: add `--json` and `-o <file>` for the final message; model from config, or detected from the latest `~/.codex/sessions` file |
| `kimi -p` | kimi reviewer | **unverified: estimate** | the probe hit Kimi's quota; `stream-json` printed no usage, and `~/.kimi-code/sessions/*/wire.jsonl` has only a context `tokens` number | — | no | re-probe after the quota reset; until then ~chars/4 |
| OpenRouter HTTP | kimi fallback | exact | `usage.{prompt_tokens, completion_tokens, prompt_tokens_details.cached_tokens, cost}` (with `"usage":{"include":true}`) | read | yes | parse it |
| Z.ai HTTP | zai reviewer, ping | exact | `usage.{input_tokens, output_tokens, cache_read_input_tokens}` | read | no | parse it |
| `opencode run --format json` | tier 3a | exact | `part.tokens.{input, output, cache.read, cache.write}`, `part.cost` | read + write | yes (Zen-equivalent) | build: add `--format json`; the INFRA watcher still works per line |
| `cmd -p --output-format json` | tier 3b | exact | final `usage.{inputTokens, outputTokens, cacheReadTokens, cacheWriteTokens}` | read + write | no | build: add the flag inside bwrap |
| main session (orchestrator) | Task orchestration | `~` | `~/.claude/projects/<slug>/<session>.jsonl`: assistant `message.usage` + `message.model` + `timestamp`, summed over the Task window | read + write | no | `bin/telemetry transcript --since <task start>` |
| judgment subagents (verifier, grilling) | verify, spec | `~` | the same transcript plus subagent sidechain records, if present; otherwise an estimate from the brief and the reply | read + write | no | Phase 2 confirms where subagent usage lands |

Estimates: `ceil(chars/4)` for input (prompt + diff + files sent) and for output, cache 0, marked `~`. A value is never left blank. Cost is always computed from `[prices]`, so all routes are comparable. A tool's own reported cost is stored alongside as `cost_reported_usd`, for cross-checking only.

Ledger line (`~/.local/state/forge/usage/<project>/<task>.jsonl`):

```json
{"ts":"2026-11-12T10:41:07Z","task":"T-007","phase":"review","role":"reviewer-openai","model":"gpt-6.1-sol","route":"cli:codex","in":15185,"out":412,"cache_read":12288,"cache_write":0,"exact":true,"cost_usd":0.0066,"cost_reported_usd":null,"attempt":1,"outcome":"pass","reason":"2 findings, 1 survived"}
```

Every string field passes through the secret scan before it is written, and the `reason` is cut to 120 characters.

---

## d) Price mapping (OpenRouter `/api/v1/models`, fetched 2026-11-12; $ per 1M tokens)

| forge id | OpenRouter slug | input | output | cache read | cache write | note |
|---|---|---|---|---|---|---|
| opus → claude-opus-5-5 | anthropic/claude-opus-5.5 | 4.00 | 20.00 | 0.20 | 5.00 | |
| sonnet → claude-sonnet-5-5 | anthropic/claude-sonnet-5.5 | 2.00 | 10.00 | 0.10 | 2.50 | |
| haiku-5-5 → claude-haiku-5-5 | anthropic/claude-haiku-5.5 | 0.10 | 0.50 | 0.01 | 0.125 | ⚑ see below |
| tier 2 GLM (served_model glm-5.3) | z-ai/glm-5.3 | 0.0699 | 1.40 | 0.0689 | — | ⚑ served model must be set |
| glm-5.3-flash (pings) | z-ai/glm-5.3-flash | 0.0399 | 0.0784 | 0.03 | — | |
| bin/review zai default `glm-4.6` | z-ai/glm-4.6 | 0.50 | 2.00 | 0.10 | — | ⚑ stale default (see g) |
| opencode-go/deepseek-v4.1-flash | deepseek/deepseek-v4.1-flash | 0.022 | 0.40 | 0.004 | — | |
| cmd deepseek/deepseek-v4.1-flash | deepseek/deepseek-v4.1-flash | 0.022 | 0.40 | 0.004 | — | |
| codex (detected gpt-6.1-sol) | openai/gpt-6.1-sol | 2.00 | 10.00 | 0.10 | 2.50 | ⚑ config says `detect`; pin it |
| kimi-code/kimi-for-coding | (none listed) → moonshotai/kimi-k3 | 0.192 | 16.00 | 0.182 | — | ⚑ mapped by assumption |
| moonshotai/kimi-k3 (fallback) | moonshotai/kimi-k3 | 0.192 | 16.00 | 0.182 | — | |

Needs a manual entry or a decision (flagged with ⚑ in `_checks.md` until set):
1. **kimi-for-coding:** OpenRouter has no such slug. I propose `moonshotai/kimi-k3` as the API equivalent; confirm, or give a `[prices.override]`.
2. **Tier 2 served model:** Z.ai decides what Claude Code's opus/sonnet aliases map to. Proposed: `served_model = "glm-5.3"` in `[roles.build.tier2]`, unless you set GLM_MODEL.
3. **codex model:** pin `reviewers.openai.model = "gpt-6.1-sol"`, or keep `detect` (read from the latest codex session file).
4. **Haiku price mismatch:** `claude -p` priced the probe at $0.000706 (`costBasis: list`), but OpenRouter's rates give about $0.00044. Proposed default: OpenRouter, as you asked. Add `[prices.override]` for the three Claude models if you'd rather match Anthropic's list price.

Config shape:

```toml
[prices]
source = "https://openrouter.ai/api/v1/models"
refreshed_at = "2026-11-12T09:10:00Z"     # refresh at most daily, by bin/telemetry prices
[prices.models."claude-opus-5-5"]
slug = "anthropic/claude-opus-5.5"
input = 4.0
output = 20.0
cache_read = 0.2
cache_write = 5.0
source = "openrouter"
date = "2026-11-12"
[prices.override."kimi-code/kimi-for-coding"]   # always wins over a refresh
input = 0.192
output = 16.0
cache_read = 0.182
cache_write = 0
source = "manual: = moonshotai/kimi-k3"
date = "2026-11-12"
```

`bin/telemetry prices` rewrites only the `[prices.models.*]` tables (and `refreshed_at`), never `[prices.override]`, and commits the config repo with the message "prices: refresh from OpenRouter".

Subscription limits shown where they are visible: the Kimi quota state (from the ping or a 429), opencode Go limit errors, and Command Code `/usage` (not scriptable from `-p`, so not shown). Claude plan usage isn't readable from the CLI, so it is shown as "n/a".

---

## e) Sample Task note (fake data)

```markdown
---
type: task
status: done
stage: 5
tier: 2
story: "[[Story-demo]]"
epic: "[[Epic-demo]]"
project: forge-selftest
pr: https://github.com/Rizkin/forge-selftest/pull/2
blocked_by: []
updated: 2026-11-12
tokens_total: 412380
cost_usd: 0.61
attempts: 3
fix_rounds: 1
fallthroughs: 1
spend_warning: true
---
# T-007: add pow() with negative-exponent ValueError

**Parent:** [[Story-demo]] / [[Epic-demo]]
**Test seam:** public function `calc.pow`.
**Tier:** 2 because single function, clear spec.

## Acceptance criteria
- [x] pow(a, n) returns a ** n for n >= 0
- [x] n < 0 raises ValueError("negative exponent")

## Notes for a cold start
Merged by squash. Tier 3 opencode hit Go limit, fell through to GLM.

> [!abstract]- Usage: 412,380 tokens · $0.61 API-equivalent
> | phase | model | route | in | out | cache r/w | exact | $ |
> |---|---|---|---|---|---|---|---|
> | orchestrator | claude-opus-5-5 | main session | ~38,200 | ~6,100 | ~210,000 / ~24,000 | ~ | 0.36 |
> | build | deepseek-v4.1-flash | cli:opencode | 9,473 | 3 | 0 / 0 | ✓ | 0.0002 |
> | build | glm-5.3 | cli:claude-on-zai | 41,880 | 3,920 | 52,000 / 0 | ✓ | 0.012 |
> | review | gpt-6.1-sol | cli:codex | 15,185 | 412 | 12,288 / 0 | ✓ | 0.0066 |
> | review | kimi-k3 | http:openrouter | 3,210 | 540 | 0 / 0 | ✓ | 0.0093 |
> | verify | claude-opus-5-5 | subagent | ~22,400 | ~1,900 | ~0 / ~0 | ~ | 0.13 |
> | fix | glm-5.3 | cli:claude-on-zai | 8,120 | 1,150 | 9,000 / 0 | ✓ | 0.0028 |
> | lessons | claude-haiku-5-5 | cli:claude -p | 1,240 | 180 | 3,489 / 0 | ✓ | 0.0006 |
> | **total** | | | **~139,708** | **~14,205** | **~286,777 / ~24,000** | ~ | **0.61** |

> [!warning]- Failures and iterations: 3 attempts · 1 fix round · 1 fallthrough
> - build #1 opencode: fallthrough, "Go usage limit reached" → GLM.
> - review: codex found missing pow(0, 0) test → fix round 1 added it.
> - verify #1 FAIL: lint (unused import) → fix round 1; verify #2 PASS.

> [!note]- Lessons
> - Specs for math helpers should state the 0**0 convention up front.
> - opencode Go limit hit mid-day; consider GLM first for small Tasks in the afternoon.
```

The visible part is the frontmatter (18 lines) plus the body (12 lines), with the callouts folded. That doesn't fit 25 lines, so I propose the cap counts body lines only, as the six new frontmatter fields would otherwise eat it (see g, item 2).

Board card with the warning: `T-007-pow<br>story [[Story-demo]] · tier 2 · [PR](...) · ⚠ $0.61`.

---

## f) Timing budget

| item | budget | basis |
|---|---|---|
| quick: config, secrets mode, `command -v` ×6, toml parse | 0.1s | local |
| quick: vault write probe (9P on /mnt/c) | 0.3s | create and delete one file |
| quick: `gh auth status` + REST push + REST runs, in parallel | 1.5s | 3 calls on threads |
| quick: bwrap probe | 0.1s | |
| quick: ping cache read, background refresh spawn | 0.05s | detached, not awaited |
| quick: render `_checks.md` | 0.2s | |
| **quick total** | **≈2.5s typical, 10s hard cap** (per-check timeout 4s) | |
| quick, worst case: tier1 ping stale or failed | +4–5s | probe today: 4.2s |
| full: all 10 pings in parallel | ≈9s | slowest probe today: codex 8.2s |
| full: tests on main | the project's test time | |
| telemetry: ledger append (one call) | < 5ms | `O_APPEND` single line |
| telemetry: parse tool JSON | < 50ms | in-process |
| telemetry: transcript scan for the Task window | < 0.5s | files modified since Task start only |
| telemetry: render Task note | < 0.3s | |
| telemetry: price lookup | < 10ms | daily refresh ≈1s, at most once a day |
| telemetry: lessons (Haiku) | ≈4–6s, once per Task, in the background | |
| **telemetry overhead per phase** | **< 1s**; a hard 3s timeout, after which it skips and logs | |

---

## g) Conflicts with existing forge rules

1. **Haiku writes vault notes** (`reference/vault.md`, SKILL.md): telemetry frontmatter and callouts would be written by `bin/telemetry render`. Amendment: "Scripts write telemetry fields and callouts; Haiku subagents write everything else." Lessons are drafted by Haiku through `claude -p` (logged, exact tokens), and the script inserts them.
2. **Task note ≤ 25 lines:** six new frontmatter fields push the visible part over 25. Proposed: "body ≤ 25 lines, folded telemetry callouts excluded". Otherwise the body has to shrink.
3. **Fail closed now covers Dataview and opencode:** `bin/preflight` currently FAILs when Dataview or opencode is missing. Your registry makes both optional. That's a deliberate loosening; confirm.
4. **Never write secrets:** the ledger stores error reasons from tools. Mitigation: every string goes through the `bin/review` secret scan, gets redacted and is cut to 120 characters before writing. Applies to ping details and `_checks.md` too.
5. **Tier 2 misreports model and cost:** Claude Code on Z.ai reports Claude model names and Claude prices. Without `served_model` the board would show Opus spend for GLM work.
6. **`bin/build` output:** tier 1 and 2 use `--output-format text` and stream to your terminal. Exact tokens need `stream-json`, so build will render text from the events. Visible output barely changes, but the code path does.
7. **GraphQL:** a push-access check through `gh repo view --json viewerPermission` is GraphQL, which fine-grained tokens fail on (merge-safety rule). Registry uses REST `repos/O/R` `.permissions.push`.
8. **Red-before-green with a baseline:** `reference/tdd-rules.md` and the Stage 5 verifier need a sentence: "Baseline failures (from `_checks.md`) may stay red; any new failure fails; a test must be red before its fix unless it is in the baseline."
9. **Project registry in config.toml:** adds `[projects.<name>]` (remote, test_cmd, baseline_failures, first_checked). Full mode writes it and commits the config repo. That is a new config key, a public contract under the bug-fix rule, so it goes through this approval.
10. **`bin/review` zai default model is `glm-4.6`** (no `model_id` in config). Likely stale against glm-5.3. Telemetry would price it as 4.6. Proposed: set `reviewers.zai.model_id = "glm-5.3"`.
11. **Kimi is quota-blocked today:** the kimi reviewer currently falls back to OpenRouter (pay-per-use), and the checks will show this as a warning. It's also why Kimi token reporting is unverified.
12. **Notes policy:** telemetry callouts in Task notes become allowed. No progress notes elsewhere; `_checks.md` and `_prerequisites.md` are generated status files, not session notes. Confirm they count as allowed.
13. **Telemetry never in repos or PR bodies:** the ledger and ping cache live in `~/.local/state/forge/`. `bin/telemetry` refuses to write under a git worktree or the vault, except the Task note callouts and frontmatter. The PR template is unchanged.

## Open decisions for you
- d1 kimi-for-coding price = kimi-k3? d2 `served_model = glm-5.3`? d3 pin codex `gpt-6.1-sol`? d4 Claude prices: OpenRouter, or an override with Anthropic list prices?
- g2 cap counts body only? g3 Dataview and opencode become warnings? g10 zai reviewer → glm-5.3?
