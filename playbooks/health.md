# Health: codebase architecture and retros

Entry for "what's wrong with this codebase", "where should we refactor", "retro".

## Architecture candidates (improve-codebase-architecture, condensed)

1. **Scope by evidence**: `git log` hot spots (most-changed, most-bug-fixed files) over the last N months; pick top areas.
2. **Explore** each with a fresh-context subagent (read-only, Opus): module shape, callers, friction, tests.
3. **Deletion test**: imagine deleting the module; if complexity vanishes it was a pass-through, if it spreads to callers it earned its keep.
4. **Vocabulary** (`reference/red-flags.md`): shallow module, information leakage, temporal decomposition, pass-through, split ownership, two ways to do one task, importable internals, hand-synced list.
5. **Report** to `$TMPDIR/forge-health-<date>.md` (plain markdown, not the vault): per candidate: problem, evidence (paths, commits), the benefit, rating **Strong / Worth exploring / Speculative**. Propose no interfaces yet.
6. User picks. Grill the chosen candidate (`reference/grilling.md`), then it becomes an **Epic** (stage 2). Rejected with a lasting reason → offer an ADR (all three tests).

Refactors are features: they go through the normal lifecycle and Stage 4, not a special playbook.

## Retro

Look at merged PRs, reverted commits, repeated review findings, and Task notes from the period. Write 5-10 lines: what repeated, what to encode in structure (types, tests, lint) rather than prose. Propose forge edits for the user to approve.
