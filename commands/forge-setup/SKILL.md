---
name: forge-setup
description: Run forge preflight and walk through first-time setup (config, secrets file, vault Forge dir, Dataview, tiers, reviewers).
disable-model-invocation: true
---

1. Run `~/.claude/skills/forge/bin/preflight`. Show PASS/FAIL/SKIP lines.
2. For each FAIL, walk the fix one step at a time (wizard style). Human-only steps (Obsidian plugin install, logins) are scripted instructions; use `~/.claude/skills/forge/bin/wizard-template.sh` for multi-step ones. Ask before installing anything.
3. First run with no `Forge/` content: ask, then create `Forge/_dashboard.md` from `templates/dashboard.md`.
4. Never print or write secret values; check variable names only.
5. Rerun preflight and report.
