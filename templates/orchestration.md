---
type: orchestration
project: PROJECT
approved_at: 
approved_hash: 
---
# Orchestration: PROJECT

The JSON block is the truth; the table under it is regenerated on every write. Produce this note with `bin/orchestration note --project PROJECT`:
it copies the global default (`reference/orchestration.json`) so the approved hash covers exactly what will run. Change a node by editing
its fields in the block, or record `{"patch": {"<node id>": {fields}}}` on top of the default. A Task note may carry an
`## Orchestration override` section with a block of the same kind. Hard gates stay unless the user explicitly agrees to remove one.

```forge-orchestration
{"v": 1, "nodes": []}
```

| # | Step | Kind | Agent | Gate |
|---|---|---|---|---|
