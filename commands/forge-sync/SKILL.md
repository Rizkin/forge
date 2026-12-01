---
name: forge-sync
description: Check pstack, Matt Pocock's skills and gstack upstream on GitHub and propose forge edits one at a time.
disable-model-invocation: true
---

1. Run the `bin/sync check` that ships beside this skill, resolved from this skill's own folder (follow the skill's symlinks to the real `commands/forge-sync/`, then `../../bin/`), never from a hardcoded install path (shallow clones from GitHub into a temp dir; never installed copies).
2. For each affected forge file, one at a time: read the upstream diff, draft a condensed edit (no verbatim copying), show it, and ask to apply.
3. On approval: apply, run `bin/sync ack <forge_file>`, and commit in the forge repo (one commit per applied edit, message states the upstream change).
4. On rejection: leave the lock unchanged so it resurfaces next time, unless the user says to ignore it.
5. `bin/sync clean` at the end. Never modify the installed packs.
