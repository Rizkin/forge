---
name: forge-setup
description: Run forge's full pre-run checks and walk through first-time setup (config, secrets file, vault Forge dir, tiers, reviewers, project CI and tests).
disable-model-invocation: true
---

1. From the project repo (or anywhere, for the machine only): run the `bin/checks --mode full` that ships beside this skill. Resolve `bin/` from this skill's own folder (follow the skill's symlinks to the real `commands/forge-setup/`, then `../../bin/`), never from a hardcoded install path. Add `--machine-only` outside a project. Show the table and `status:` line.
2. The script prints one `NEXT:` blocking item at a time with numbered fix steps. Walk the user through it, then run the printed `bin/checks --only <id>`; repeat until no blocking items remain. Human-only steps (Obsidian plugins, logins) are scripted instructions; use `bin/wizard-template.sh` for multi-step ones. Ask before installing anything.
3. `tests-on-main` red: ask once, fix main first (a fix Task) or accept the failures as a baseline (`bin/checks --baseline fix-first|accept`). Never ask again for the same failures.
4. `ci-workflow` missing: offer `templates/ci-minimal.yml` as a small PR (TEST_CMD = the project's test command).
5. Never print or write secret values; checks look at variable names only.
6. Report the final `status:` and the path of `_checks.md`. Optional items (⚠) never block; forge routes around them.
