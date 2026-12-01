---
name: forge-review
description: Run the forge reviewer panel (other model families) on the current branch diff and triage findings.
disable-model-invocation: true
---

1. Run the `bin/review` that ships beside this skill, resolved from this skill's own folder (follow the skill's symlinks to the real `commands/forge-review/`, then `../../bin/`), never from a hardcoded install path: `bin/review --base <main-branch> [--builder <family>] [--n N]`. Builder family: anthropic (Tier 1), zai (Tier 2 or GLM Tier 3), else none.
2. Report which families ran and which were skipped (say so if fewer than N).
3. Triage each finding with `reference/bugbot-rubric.md`: a finding stands only if a run proves it. Fix, dismiss with reason, or ask.
4. The secret scan refuses to send on a hit; fix it and rerun.
