# Stage 6: Release, operate, learn

1. **Release readiness**: all Tasks of the Epic done, docs updated (README, GLOSSARY, ADRs), changelog entry if the repo keeps one.
2. **Deploy / publish** only through **G3 (HARD)**: show exactly what will happen, rollback, and blast radius; wait for confirmation. Never force-push, delete data or write to production without it.
3. **Post-release check**: run the smoke path against the released artifact; record result in the Epic.
4. **Retro** (short): what surprised us, what a spike or reviewer caught, what cost time. Write 5-10 lines to `Forge/<project>/retro-<date>.md`.
5. **Learn**: for each repeatable lesson, propose an edit to forge itself or the repo's docs. Encode lessons in structure (types, tests, lint) before prose. User approves each; each applied forge edit is a commit in the forge repo.
6. Epic `status: done`; dashboard updates itself.
