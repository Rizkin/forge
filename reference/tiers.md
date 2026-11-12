# Tiers and routing

Routing is by provider, not alias. Definitions live in `~/.config/forge/config.toml` (`[roles]`). Builders run via `bin/build <task-id> [--tier N] [--dry]`; reviewers via `bin/review`.

| Role | Who |
|---|---|
| Judgment (grilling, spec, design, gate summaries, bug review, verifier) | Opus |
| Status checks, vault note writing | Haiku 5.5 subagents (fence in each brief) |
| Main session | whatever `/model` selects |
| Build Tier 1 (hardest) | Sonnet via `claude -p`, Anthropic subscription login. Strip `ANTHROPIC_*` and Z.ai vars. Never an API key. |
| Build Tier 2 | GLM (`served_model`, glm-5.3): a separate Claude Code process pointed at Z.ai, own config dir and worktree. It reports Claude model names and costs; telemetry ignores those and uses `served_model`. |
| Build Tier 3 | first verified of opencode, Command Code, GLM; per-Task override via `tier3_tool:` in the Task note |

`to-tickets` proposes a tier per Task with a reason; tiers are approved at G2. Bug fixes: forge picks and reports.

## Reviewer pool

Families: openai (`codex`, model `gpt-6.1-sol`), kimi (`kimi -p`; on quota, OpenRouter `moonshotai/kimi-k3`), zai (direct API, model `glm-5.3-flash` from `reviewers.zai.model_id`), anthropic (`claude -p`, login). Pool = all available minus the session's family minus the builder's family. Default N=3 (`n=1` etc. overrides). If fewer are available, run fewer and say so. Tier 2 or GLM-built Tier 3 → zai excluded → typically 2 reviewers (openai, kimi). Kimi-built (opencode/kimi-k3) → kimi excluded → 2 reviewers (openai, zai); the review summary says so. `bin/build` prints `builder_family` for `--builder`. Tier 1 on a Claude session → openai, kimi, zai.

## Rules

- Strip foreign env per route; pass secrets to a process by env mapping only, never on the command line, never to files.
- Secret scan runs on every diff before it is sent to a provider; `.env` and secrets files are never sent.
- Builders get the Task brief, not the whole conversation.
- A tier that fails the same gate twice: stop, test the shared assumption, then re-tier or re-spec.

## Command Code (Tier 3, sandboxed)

Runs with `--yolo` only inside bubblewrap (`bin/build` refuses without `bwrap` and never falls back to plain `--yolo`). Sandbox: worktree read-write (plus the repo's git store, with `config` and `hooks` read-only so commits work); `/usr`, an allowlist of `/etc`, and the node install read-only; HOME is an empty tmpfs; no secrets file, gh login, ssh or forge repo visible; env is PATH, HOME, TERM, `COMMAND_CODE_API_KEY` plus non-secret git identity; network on, no git credentials, so it can commit but not push. `--scope GLOBS` is required: after the run `bin/build` fails if any changed path is outside the scope or any ref other than the worktree branch moved. Then the usual verifier, reviewers, CI gate. Model `deepseek/deepseek-v4.1-flash` (family deepseek, printed as `builder_family`). Proof: `python3 tests/sandbox_proof.py <worktree>`.
