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
- **HARD:** G1 go/no-go after Shape; G2 spec and tickets approved; G3 irreversible actions (deploy, data deletion, force-push, production writes).
- **SOFT:** everything else; forge picks a default and flags it in the report. Bug fixes skip G2 unless a public contract changes.

## Commands
`/forge-setup` (preflight and first-run walkthrough) · `/forge-sync` (upstream changes, one at a time) · `/forge-review` (reviewer panel on the current diff) · `/forge next <project> <task>` (cold-start the next ticket after `/clear`).
Symlinks: `~/.claude/skills/forge-setup` → `forge/commands/forge-setup`, and likewise for the other two.

## Models
Judgment: Opus. Status and vault writes: Haiku subagents. Build tiers: 1 Sonnet via `claude -p` (subscription login), 2 GLM through a separate Claude Code process on Z.ai, 3 opencode (Go) → Command Code (bubblewrap-sandboxed `--yolo`) → GLM. Reviewers: families other than the session's and the builder's, N=3 by default (`bin/review`). Details: `reference/tiers.md`.

## Config and secrets
- Config: `~/.config/forge/config.toml` (no secrets).
- Secrets: `~/.config/forge/secrets.env`, mode 600, `NAME=value` lines, sourced by your shell. forge reads names only, never prints, logs or writes values, and never sends `.env` or secrets files to a provider (secret scan is always on).
- Never uses `ANTHROPIC_API_KEY`; Claude calls use the subscription login.
- Preflight on every run: `bin/preflight` (strict, fail closed). Installs always ask first.

## Vault tracking
Only under `<vault>/Forge/` (fence). Task frontmatter is the single source of truth; `_board.md` per project and `_dashboard.md` are Dataview queries only. Install Dataview yourself and enable "JavaScript queries". forge does not commit the vault. See `reference/vault.md`.

## Sync and self-refinement
`/forge-sync` shallow-clones the three upstreams from GitHub, compares with `sources.lock.json`, and proposes condensed edits one at a time. Each applied edit is a commit in this repo. forge also proposes edits to itself from retros; you approve each.

## Layout
`SKILL.md` router · `stages/` · `playbooks/` · `reference/` · `commands/` · `bin/` (`preflight`, `review`, `build`, `sync`, `watch-pr/` needs bun, `worktree-audit.sh`, `wizard-template.sh`) · `templates/` · `sources.tsv` + `sources.lock.json` → `SOURCES.md`.
