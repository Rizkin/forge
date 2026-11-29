---
type: story
status: todo
epic: "[[Epic-SLUG]]"
project: PROJECT
updated: DATE
---
# Story: TITLE

User outcome in one or two sentences. Tasks are found by query, not listed here.

> [!example]- Acceptance examples
> | id | Given/When/Then | What the user sees | Result |
> | --- | --- | --- | --- |
> | S-01 | Given ..., when ..., then ... | ... | pass/fail |

```dataview
TABLE status, tier, pr FROM "Forge/PROJECT" WHERE type = "task" AND story = this.file.link SORT file.name ASC
```
