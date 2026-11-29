# Stage 6: Release, operate, learn

1. **Release readiness**: all Tasks of the Epic done, docs updated (README, GLOSSARY, ADRs), changelog entry if the repo keeps one.
2. **Sign-off, G4 (HARD)**, before any user-visible release (per Epic, or per Story when the Epic has `signoff: story`): show the user the acceptance packs (Story notes) and ask for sign-off. Merging a Task stays soft. Record in the Epic (or Story) frontmatter `accepted_by`, `accepted_on: YYYY-MM-DD` and `waived: [<example ids>]` (or `[]`), plus a `## Sign-off` receipt of at most 3 lines: what was accepted, on what evidence, and what was waived (Haiku writer). Then `bin/signoff check --project P --epic SLUG [--story SLUG]` must exit 0. A release with no user-visible change skips G4; say so in the G3 summary.
3. **Deploy / publish** only through **G3 (HARD)**, and for a user-visible release only after G4 passed: show exactly what will happen, rollback, and blast radius; wait for confirmation. Never force-push, delete data or write to production without it.
4. **Post-release check**: run the smoke path against the released artifact; record result in the Epic.
5. **Retro** (short): what surprised us, what a spike or reviewer caught, what cost time. Write 5-10 lines to `Forge/<project>/retro-<date>.md`.
6. **Learn**: for each repeatable lesson, propose an edit to forge itself or the repo's docs. Encode lessons in structure (types, tests, lint) before prose. User approves each; each applied forge edit is a commit in the forge repo.
7. Epic `status: done`; dashboard updates itself.
