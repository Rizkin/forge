# Comments: near zero

Replaces any earlier "keep why-comments" policy.

Keep only:
- license headers
- public API docs (what callers need)
- links that explain what code cannot
- behavior forced by an external dependency (and say which)

A comment explaining a surprise is a smell: **refactor instead** - rename, extract, add a type, or add a test that pins the behavior. Order: architecture → types → tests → docs.

Delete comments that restate code, narrate changes ("added", "fixed"), mark TODOs without an owner and ticket, or hold commented-out code. Applies to builder briefs and reviewers.
