---
name: forge
description: Use for any build work - new project idea, feature in an existing repo, bug or debugging, codebase health/retro/perf. Runs shape, spec, de-risk, build, validate, release with gates, tiered builders and cross-family reviewers.
---

# forge

Run preflight first: `bin/preflight` (strict, fail closed). Config: `~/.config/forge/config.toml`. Secrets: never print, log or write them anywhere.

## Route (pick one, say which, one line)

| Request | Entry | Read |
|---|---|---|
| New project idea | Shape → full lifecycle | `stages/1-shape.md` |
| Feature / refactor in existing repo | Specify → build | `stages/2-specify.md` (skip Shape unless scope is unclear) |
| Bug, error, regression, "debug this" | Bug fix | `playbooks/bugfix.md` |
| Slow / perf | Perf | `playbooks/perf.md` |
| Health, architecture, retro, "what should we fix" | Health | `playbooks/health.md` |
| Huge, foggy effort | Wayfinder | `playbooks/map.md` |

Ambiguous: pick the likeliest, state it and why, proceed (ask only at a HARD gate). Two symptoms: take the first stated, flag the other as a follow-up pass. Too vague to route ("make it better"): default to Health (read-only), say so.

`/forge next <project> <task-id>`: cold start on that Task note (Stage 4 → 5), nothing else loaded.

## Stages

1 Shape · 2 Specify & design · 3 De-risk · 4 Build in slices · 5 Integrate & validate · 6 Release/operate/learn. Read only the current stage file in `stages/`.

## Gates

HARD (stop until user confirms): **G1** go/no-go after Shape. **G2** spec and tickets approved before building. **G3** irreversible actions (deploy, data deletion, force-push, production writes). Everything else is SOFT: decide, flag in the report. Before G2 be fully interactive; after G2 proceed, stop only if a call would change the approved spec.

## Always

- Rules: `reference/principles.md`, `reference/comments.md` (near-zero comments), `reference/tiers.md` (who builds, who reviews).
- Tracking lives only in the vault: `reference/vault.md`. Fence: read/write only inside `<vault>/Forge/`. Never touch `.obsidian/`.
- Context: one ticket per session. After a ticket finishes, print the exact command to paste after `/clear` for the next.
- Reviews: `bin/review` (N=3 default, families other than session's and builder's).
- Merge: only after independent verifier PASS and green CI: `reference/merge-safety.md`.
- Commands: `/forge-setup`, `/forge-sync`, `/forge-review`.
