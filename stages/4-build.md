# Stage 4: Build in slices

One Task per session. Start cold from the Task note (`reference/vault.md`).

## Start

1. Read the Task note, its Story and Epic. Set `status: doing`, `stage: 4` (via Haiku writer).
2. Check `blocked_by` are all done. If not, say so and stop.
3. Branch from main: `forge/<task-id>-<slug>` in its own worktree (`bin/worktree`-style: `git worktree add ../<repo>-<task-id> -b <branch>`).
4. Dispatch the builder by tier with `bin/build <task-id>` (`reference/tiers.md`). The main session orchestrates; it does not build Tier 1-3 tasks itself unless the user says so.

## Builder brief (include verbatim)

- Task note contents, glossary and ADR pointers, the confirmed test seam.
- TDD (Matt's): red before green, one seam, one test, one minimal implementation per cycle, vertical slices, never all tests first. Tests verify behavior through public interfaces; expected values come from independent literals; mock only at system boundaries (see `reference/tdd-rules.md`). Bug regressions: pstack's rule in `playbooks/bugfix.md`.
- Comments: `reference/comments.md`.
- Throughput check before starting: blocking first steps, independent workstreams, shared mutable state, smallest safe decomposition.
- Never read or send `.env` or secrets. Stay in the worktree. Commit small, message states why.
- Done = acceptance criteria met, tests green, diff self-reviewed against `reference/red-flags.md`.

## Finish

Push the branch, move to Stage 5. Print the next-ticket command (see Stage 5 end).
