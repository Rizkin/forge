# Stage 2: Specify & design

Goal: an approved spec and tickets. Ends at **G2 (HARD)**. Grilling, spec and tickets all run in one session (Opus).

1. **Ground.** Read `GLOSSARY.md`, ADRs, and the code in the area. Facts are your job: use a fresh-context subagent for lookups, never ask the user for what you can find.
2. **Grill** (`reference/grilling.md`). Work the design tree in rounds; each question carries your recommended answer, phrased so "yes" accepts it. Done when the frontier is empty and the user confirms shared understanding.
3. **Design.** For anything non-trivial: sketch at least two shapes, compare by `reference/red-flags.md` and the deletion test, agree one with the user. Rationale goes into the spec (Implementation Decisions). A load-bearing rejection → offer an ADR (hard to reverse + surprising + real tradeoff, all three).
4. **Seams.** Name the test seams (prefer existing, highest possible, ideally one). Confirm with the user. No test is written at an unconfirmed seam.
5. **Spec → Epic.** Template in `templates/epic.md`: Problem, Solution, User stories, Implementation decisions (no file paths or code, except prototype-derived snippets), Testing decisions, Out of scope, Deferred. Cap 40 lines in the note; link longer prose.
6. **Roles and skills.** List the roles a human team would need for this project. For each: why the project needs it, what it owns here, which parts of the work it covers. Map each to the nearest catalog role (`bin/skills role "<name>"`) and shortlist skills for its responsibilities (`bin/skills search "<need>"`); pick up to 3 per role and label each EXACT (written for this role or technology), RELATED (covers part), NEAREST (closest available; say what it misses) or GAP (nothing usable; no skill). Approved local collection only: never fetch, never write a skill. Write `Forge/<project>/Roles.md` from `templates/roles.md` and link it from the Epic.
7. **Stories** (cap 15 lines each): clusters of tickets sharing a user outcome.
8. **Tickets → Tasks** (cap 25 lines each). Tracer-bullet vertical slices, sized for one fresh context, prefactor first. Wide refactor: expand, migrate in batches, contract. Each Task is a cold start: parent Story and Epic, acceptance criteria, `blocked_by`, test seam, tier (1-3, with reason), `work_class` (`spike` only for work whose output is a decision; else `production`), plus frontmatter per `reference/vault.md`, plus `roles`, `skills` (at most 3, most relevant first) and `verify_skills` (at most 1, a QA or review skill) from `Roles.md`.
9. **Quiz**: granularity, edges, merge/split. Iterate.
10. **G2.** Present: Epic summary, the role and skill table (NEAREST and GAP rows called out), ticket table (id, title, blocked_by, tier, work_class), top risks. Wait for approval. Tiers and skills are approved here.

Then create `Forge/<project>/_board.md` once (from `templates/board.md`) and `Forge/_dashboard.md` if missing. Writes go via Haiku subagents with the fence in the brief (`reference/vault.md`).

Only bug fixes may skip G2, and only when they change no public contract (see `playbooks/bugfix.md`); features always hit G2. Public contract = function/API others call, DB schema, CLI flags, output/file format, config key.
