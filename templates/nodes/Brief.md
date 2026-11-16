<!-- Forge node prompt: Brief. The rules block the builder's brief ends with (the Task note and the Task doc line come first, added by the runner). A project copy at Forge/<project>/Prompts/<node id>.md replaces this file. This comment is not sent. -->
## Rules for this run (fixed)

- TDD: red before green, one seam, one test, one minimal implementation per cycle, vertical slices, never all tests first. Tests verify behavior through public interfaces; expected values come from independent literals; mock only at system boundaries (reference/tdd-rules.md).
- Comments: reference/comments.md.
- Throughput check before starting: blocking first steps, independent workstreams, shared mutable state, smallest safe decomposition.
- Never read or send `.env` or secrets. Stay in the worktree. Commit small, message states why.
- Never launch another agent CLI or model (opencode, codex, claude, kimi, cmd, command-code, pi, directly or through `uv run`, `npx`, `bunx`, `bash -c`): it would run outside the lane caps, the usage ledger and review. Do the work yourself.
- Done = acceptance criteria met, tests green, diff self-reviewed against reference/red-flags.md.
