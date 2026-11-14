# Tiers and routing

Routing is by provider, not alias. Definitions live in `~/.config/forge/config.toml` (`[roles]`). Builders run via `bin/build <task-id> [--tier N] [--dry]`; reviewers via `bin/review`.

| Role | Who |
|---|---|
| Judgment (grilling, spec, design, gate summaries, bug review, verifier) | Opus |
| Status checks, vault note writing | Haiku 5.5 subagents (fence in each brief) |
| Main session | whatever `/model` selects |
| Build Tier 1 (hardest) | Sonnet via `claude -p`, Anthropic subscription login. Strip `ANTHROPIC_*` and Z.ai vars. Never an API key. |
| Build Tier 2 | GLM (`served_model`, glm-5.3): a separate Claude Code process pointed at Z.ai, own config dir and worktree. It reports Claude model names and costs; telemetry ignores those and uses `served_model`. Up to 80 turns (`roles.build.tier2.max_turns`); resumed once at the limit. |
| Build Tier 3 | first verified of opencode, Command Code, GLM; per-Task override via `tier3_tool:` in the Task note |
| Skills in briefs | Builders (every tier, and each `bin/ralph` iteration) get the Task's `skills:` appended to the brief by `bin/build`; the Opus verifier gets `verify_skills:`; outside reviewers get none. Source: the verified local copy (`bin/skills sync`), never a live fetch. |
| Build Tier 4 (easiest) | glm-4.5-air (`roles.build.tier4.model`) on the Tier 2 route, only through `bin/ralph` (below). Context 131072, output capped at 32768. Builder family zai. |

`to-tickets` proposes a tier per Task with a reason; tiers are approved at G2. Routine work splits by difficulty: Tier 3 for routine work that needs design inside the Task, Tier 4 for mechanical work with a test command that settles it (a rename, a template, a doc or config change, one small function with clear tests). Bug fixes: forge picks and reports.

## Tier 4: Ralph loop (`bin/ralph`)

Loop 1: up to 3 fresh-context `bin/build --tier 4` runs of the same brief, stopping early once `--check` exits 0. Progress carries between iterations only through `.forge-ralph/progress.md` in the worktree (git-excluded). Then GLM 5.3 (`roles.build.tier4.judge_model`) judges the diff and check output on the Tier 2 Z.ai route with tools off: PASS or FAIL plus up to 5 learnings. The judge shares the builder's family, so Stage 5's cross-family reviewers and the Opus verifier remain the independent check. A PASS on a failing check counts as FAIL. FAIL: loop 2, three more runs with the learnings in the brief. FAIL again: `bin/build --tier 2` takes over in the same worktree with every learning. The whole chain is one builder attempt and one fix round. Exit 75 = infra on the Z.ai route (no escalation, since Tier 2 shares that login). Judge calls use the same GLM plan allowance as the builders. Learnings: `.forge-ralph/learnings.md` and the ledger. Stage 5 reviewers and the verifier still run as usual.

## Reviewer pool

Families: openai (`codex`, model `gpt-6.1-sol`), kimi (`kimi -p`; on quota, OpenRouter `moonshotai/kimi-k3`), zai (direct API, model `glm-5.3-flash` from `reviewers.zai.model_id`), anthropic (`claude -p`, login). Pool = all available minus the session's family minus the builder's family. Default N=3 (`n=1` etc. overrides). If fewer are available, run fewer and say so. Tier 2 or GLM-built Tier 3 → zai excluded → typically 2 reviewers (openai, kimi). Kimi-built (opencode/kimi-k3) → kimi excluded → 2 reviewers (openai, zai); the review summary says so. `bin/build` prints `builder_family` for `--builder`. Tier 1 on a Claude session → openai, kimi, zai.

## Rules

- Strip foreign env per route; pass secrets to a process by env mapping only, never on the command line, never to files.
- Secret scan runs on every diff before it is sent to a provider; `.env` and secrets files are never sent.
- Builders get the Task brief, not the whole conversation.
- A tier that fails the same gate twice: stop, test the shared assumption, then re-tier or re-spec.

## Command Code (Tier 3, sandboxed)

Runs with `--yolo` only inside bubblewrap (`bin/build` refuses without `bwrap` and never falls back to plain `--yolo`). Sandbox: worktree read-write (plus the repo's git store, with `config` and `hooks` read-only so commits work); `/usr`, an allowlist of `/etc`, and the node install read-only; HOME is an empty tmpfs; no secrets file, gh login, ssh or forge repo visible; env is PATH, HOME, TERM, `COMMAND_CODE_API_KEY` plus non-secret git identity; network on, no git credentials, so it can commit but not push. `--scope GLOBS` is required: after the run `bin/build` fails if any changed path is outside the scope or any ref other than the worktree branch moved. Then the usual verifier, reviewers, CI gate. Model `deepseek/deepseek-v4.1-flash` (family deepseek, printed as `builder_family`). Proof: `python3 tests/sandbox_proof.py <worktree>`.
