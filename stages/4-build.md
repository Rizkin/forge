# Stage 4: Build in slices

One Task per session. Start cold from the Task note (`reference/vault.md`).

## Start

1. Read the Task note, its Story and Epic. Set `status: doing`, `stage: 4` (via Haiku writer). Run `bin/telemetry start --project <project> --task <task-id>` (fails open; do not wait on it).
2. Check `blocked_by` are all done. If not, say so and stop. Check the Task's test seam is recorded in the spec and approved by the tech-lead role (`stages/2-specify.md` step 4). It needs no approval from the user. If it is missing, stop: `HARD: no recorded seam; send the Task back to Specify`.
3. Branch from main: `forge/<task-id>-<slug>` in its own worktree (`git worktree add ../<repo>-<task-id> -b <branch>`).
4. **Task doc.** An Opus subagent (headless: `claude -p --model opus`) writes `docs/forge/<task-id>.md` from `templates/task-doc.md`: architecture and process in plain words a newcomer follows. Commit it alone (`docs: <task-id> architecture and process`) and `git push -u origin <branch>`. `bin/build` and `bin/ralph` refuse to start until it is on the remote. Scope added later by an approved spec change: update the doc and push before that build.
5. Dispatch the builder by tier with `bin/build --tier N --worktree DIR --prompt-file BRIEF` (`reference/tiers.md`); it logs its own usage and fallthroughs (`--phase fix` for a fix round). Tier 4: `bin/ralph --worktree DIR --prompt-file BRIEF --check "<test command>"` instead; then add `.forge-ralph/learnings.md` to the Task note under `## Tier 4 learnings` (Haiku writer). The main session orchestrates; it does not build Tier 1-4 tasks itself unless the user says so. `bin/build` appends the Task's `skills:` to the brief itself (3 skills, 6,000 words); do not paste skill text by hand. Pass `--check "<test command>"` to `bin/build` whenever the Task has a test seam: green tests decide the outcome, not the builder's exit code. **Change before retry (C2):** a fix round (`--phase fix`) and any attempt after the first need `--changed "<what is different this time>"`; `bin/build` and `bin/ralph` refuse a retry with no statement, a placeholder (`none`, `same`, `try again`) or one an earlier attempt already used, and print `RETRY REFUSED`, so nothing starts. `bin/runner` and the lanes scheduler write the statement themselves; by hand, say what changed in the prompt, tier or scope. A Task goes UP, never sideways: a tier escalation moves one step to a strictly stronger tier (tier 1 is allowed), counted against `max_tier_escalations` and the cost ceiling. A run cut off at the turn limit resumes once by itself. A `BUDGET STOP` on stderr (forgelib/budget.py: attempts, same error, tier escalations, infra fall-throughs, active minutes or cost) is final for this Task: `bin/build` has already written `## Escalation` and set `status: blocked`, `needs_user: true`, `stop_reason: po-decision`; report it to the user, do not rerun, re-tier or lift the limit yourself. Exit 76 = out of turns after the resume, the work is in the worktree: run once more with `--max-turns 160`; 76 again is a hard stop, `HARD: Task too large for one builder run; needs a split`. Exit 78 = the builder sent a change request (the `HARD: change request from the builder:` line on stderr): it is past the G2 commitment boundary, so set the Task `status: blocked` with that line as `blocked_reason`, report it to the user, and do not rerun or re-tier.

**Too large.** Before building, compare the builder's plan with the Task's `expected_files`, and only with that. If the plan far exceeds it (more than double, and at least 2 files over), or needs more than one user-visible behaviour, stop and propose a split to the user instead of building (`HARD: Task too large; needs a split`). A fixed file count is never a trigger: a Task marked `spec_path: light` that was expected to touch 3 files and plans 3 is not rejected.

## Builder brief (include verbatim)

- Task note contents (including its no-change list, oracle and expected file count; a `spec_path: light` Task gets ticket text and acceptance examples only), glossary and ADR pointers, the confirmed test seam, and the Story example ids this Task proves. The builder cannot alter the acceptance examples.
- Decision rights: change the implementation only. A needed change to user-visible behaviour, an acceptance example, a schema or public API, the hosting tier or cost, or the appetite is not made: end the reply with a `CHANGE REQUEST:` line instead (`bin/build` appends this rule to every brief).
- TDD (Matt's): red before green, one seam, one test, one minimal implementation per cycle, vertical slices, never all tests first. Tests verify behavior through public interfaces; expected values come from independent literals; mock only at system boundaries (see `reference/tdd-rules.md`). Bug regressions: pstack's rule in `playbooks/bugfix.md`.
- Comments: `reference/comments.md`.
- Throughput check before starting: blocking first steps, independent workstreams, shared mutable state, smallest safe decomposition.
- Never read or send `.env` or secrets. Stay in the worktree. Commit small, message states why.
- Never launch another agent CLI or model (opencode, codex, claude, kimi, cmd, command-code, pi, directly or through `uv run`, `npx`, `bunx`, `bash -c`): it would run outside the lane caps, the usage ledger and review. Do the work yourself.
- Done = acceptance criteria met, tests green, diff self-reviewed against `reference/red-flags.md`.

## Finish

Push the branch, move to Stage 5. Print the next-ticket command (see Stage 5 end).
