# Vault (Obsidian) tracking

Root: `/mnt/c/Users/rizwa/Documents/ObsidianVault/Forge/` (from config). **Fence:** read and write only inside it. Never list, read, search or modify anything else in the vault, including the nested Shadow_work vault. Never touch `.obsidian/`; the only allowed check is whether `.obsidian/plugins/dataview` exists. Forge does not commit vault changes (Obsidian Git does).

Notes are written by Haiku subagents; every brief starts: "Write only under <vault>/Forge/. Touch nothing else. Never write secrets."

## Layout
```
Forge/_dashboard.md
Forge/<project>/_board.md
Forge/<project>/Epic-<slug>.md      # type: epic, <=40 lines
Forge/<project>/Story-<slug>.md     # type: story, <=15 lines
Forge/<project>/T-NNN-<slug>.md     # type: task,  <=25 lines
Forge/<project>/spikes/<slug>.md    # <=10 lines
Forge/<project>/map.md, D-NNN-*.md  # wayfinder (type: decision)
```

## Task frontmatter (single source of truth)
```
type: task | story | epic | decision
status: todo | doing | blocked | done
stage: 1-6
tier: 1-3
story: "[[Story-slug]]"
epic: "[[Epic-slug]]"
project: <name>
pr: <url or empty>
blocked_by: [T-001]
blocked_reason: needs your G3 approval   # optional
updated: YYYY-MM-DD
```
A Task body must work as a cold start: parent Story and Epic, acceptance criteria, `blocked_by`, test seam, tier with reason.

Board notes contain queries only; no copied data. Updating a Task's frontmatter updates every view. On merge: `status: done`, `pr:` set.

Dataview must be installed by the user with "JavaScript queries" enabled; preflight only checks the folder exists.
