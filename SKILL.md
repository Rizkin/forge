---
name: forge
description: Use for any build work - new project idea, feature in an existing repo, bug or debugging, codebase health/retro/perf. Runs shape, spec, de-risk, build, validate, release with gates, tiered builders and cross-family reviewers.
---

# forge

Run checks first, from the project repo: `bin/checks` (auto: **full** on a project's first use, else **quick**, under 10 s; fail closed, exit 1 = stop and walk the user through `NEXT:`). Results: `Forge/<project>/_checks.md`. Config: `~/.config/forge/config.toml`. Secrets: never print, log or write them anywhere.

Telemetry is written by scripts and fails open (never wait on it, never retry it): `bin/telemetry start --project P --task T` when a Task begins, `bin/telemetry phase --phase review|verify|fix` at each phase change, `bin/telemetry event --phase verify --role verifier --outcome pass|fail --reason "…"` for verdicts, `bin/telemetry end --reviews <dir>` at Task end. `bin/build` and `bin/review` log their own calls. Never copy telemetry into a repo or PR body. Every script also writes start and end events (no content) to a local spool: `bin/obs status` shows what is running now and what is stale, `bin/reap` lists and kills processes a run left behind. See `reference/observability.md`.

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

HARD (stop until user confirms): **G1** go/no-go after Shape on the Epic's brief and prior-art decision, only once `bin/priorart check` accepts both (`stages/1-shape.md`). **G2** spec and tickets approved before building. **G3** irreversible actions (deploy, data deletion, force-push, production writes). **G4** delivery sign-off before a user-visible release: the user accepts the acceptance packs, and `bin/signoff check` accepts the record; G3 for that release comes after (`stages/6-release.md`). Everything else is SOFT: decide, flag in the report. Before G2 be fully interactive; after G2 proceed, stop only if a call would change the approved spec. Decision rights (README "Roles and decision rights"): after G2, a change to user-visible behaviour, an acceptance example, a schema or public API, the hosting tier or cost, or the appetite goes to the user, whoever proposes it; a builder exit 78 is such a change request. One more hard stop: a verifier FAIL or real CI failure after a Task's last fix round (3, or 1 for a spike; `stages/5-validate.md`; `bin/build` refuses one more). Every Task starts with a pushed architecture and process doc (`stages/4-build.md` step 4).

## Always

- Rules: `reference/principles.md`, `reference/comments.md` (near-zero comments), `reference/tiers.md` (who builds, who reviews).
- Tracking lives only in the vault: `reference/vault.md`. Fence: read/write only inside `<vault>/Forge/`. Never touch `.obsidian/`.
- Context: one ticket per session. After a ticket finishes, print the exact command to paste after `/clear` for the next.
- Reviews: `bin/review` (N=3 default, families other than session's and builder's).
- Merge: only after independent verifier PASS and green CI: `reference/merge-safety.md`.
- Commands: `/forge-setup`, `/forge-sync`, `/forge-review`.
