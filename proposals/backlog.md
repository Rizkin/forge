# Backlog

## C7 prior art: review minors (deferred by product owner 2026-11-30)
- `bin/forgelib/priorart.py`: URLs inside a `failed:` reason count as recorded results, so they pass as evidence. Deferred by product owner 2026-11-30.
- `bin/forgelib/priorart.py`: with every source failed and waived, a `build | no results` row passes, though no search returned zero results. Deferred by product owner 2026-11-30.
- `bin/forgelib/priorart.py`: `SEARCH` accepts a whitespace-only query, so an empty query counts as a recorded search. Deferred by product owner 2026-11-30.
- `bin/forgelib/priorart.py`: note sections for undeclared capabilities (template leftovers, drifted headings) are ignored rather than refused. Deferred by product owner 2026-11-30.
- `bin/forgelib/priorart.py`: the 10-line `## Prior art` cap counts non-blank lines only. Deferred by product owner 2026-11-30.
- `bin/priorart`: `--project` and `--epic` are not validated, so `..` reads outside `<vault>/Forge/` (read-only). Deferred by product owner 2026-11-30.
- `stages/2-specify.md`: the 3-line `**Prior art:**` block on `new_capability: yes` is not budgeted against the Task's 25-visible-line cap. Deferred by product owner 2026-11-30.
- `tests/test_priorart.py`: no tests for a URL in a failed reason, an empty query, an ignored undeclared section, or the hash changing on capabilities or skill_work; the CLI tests use `/tmp`, not `~/scratch/forge-testbed`, and never clean up. Deferred by product owner 2026-11-30.

## bin/review
- `--base` defaults to `main`, but this repo's main branch is `master`.
- It reviews only `git diff BASE...HEAD`; it cannot review plain text (a pasted diff or a document) without a diff.
