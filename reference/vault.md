# Vault (Obsidian) tracking

Root: `/mnt/c/Users/rizwa/Documents/ObsidianVault/Forge/` (from config). **Fence:** read and write only inside it. Never list, read, search or modify anything else in the vault, including the nested Shadow_work vault. Never touch `.obsidian/`; the only allowed check is whether `.obsidian/plugins/dataview` exists. Forge does not commit vault changes (Obsidian Git does).

Notes are written by Haiku subagents; every brief starts: "Write only under <vault>/Forge/. Touch nothing else. Never write secrets." Exceptions written by scripts: telemetry fields and callouts (`bin/telemetry`), `_checks.md` and `_prerequisites.md` (`bin/checks`), and `_board.md`/`_dashboard.md` upgrades from `templates/` (queries only).

## Layout
```
Forge/_dashboard.md
Forge/_checks.md                    # machine checks (bin/checks --machine-only), latest run only
Forge/_prerequisites.md             # generated from reference/prerequisites.toml
Forge/<project>/_board.md
Forge/<project>/_checks.md          # project checks, latest run only
Forge/<project>/Roles.md            # type: roles, one block per role (templates/roles.md); skill keys and labels only, never skill text
Forge/<project>/Orchestration.md    # type: orchestration; a forge-orchestration JSON block (the truth) plus its table; approved_at/approved_hash set at G2 (bin/orchestration)
                                    #   after G2 an edit waits in a `## Pending change` section (proposed JSON, a diff) until the user applies or discards it
                                    #   in the UI or in chat (`bin/orchestration pending --project P [--apply|--discard]`); a Task note's `## Orchestration override` works the same
Forge/<project>/Prompts/<node-id>.md # type: prompt; the project copy of a node's instruction text; wins over templates/nodes/<kind>.md (Doc, Brief, Verify, PR)
Forge/<project>/History.md          # written by bin/telemetry backfill: per Task and per route totals (never by hand)
Forge/<project>/Epic-<slug>.md      # type: epic, <=40 lines
Forge/<project>/Story-<slug>.md     # type: story, <=15 lines
Forge/<project>/T-NNN-<slug>.md     # type: task, body ~25 lines (up to 100 is fine; telemetry callouts excluded); may live in <project>/tasks/
Forge/<project>/spikes/<slug>.md    # <=10 lines
Forge/<project>/map.md, D-NNN-*.md  # wayfinder (type: decision)
```

A Story note also holds the folded acceptance pack (`bin/acceptance`, C6): `bin/acceptance record` writes it between `<!-- forge:acceptance ... -->` sentinels, and `bin/acceptance check` refuses a Story whose last Task is done but whose pack is missing, malformed, or hides a failing example (see `stages/5-validate.md`).

## Task frontmatter (single source of truth)
```
type: task | story | epic | decision
status: todo | doing | blocked | done
stage: 1-6
tier: 1-4
work_class: production | spike   # absent = production; spike = the output is a decision: no reviewers, 1 fix round (stages/5-validate.md)
story: "[[Story-slug]]"
epic: "[[Epic-slug]]"
project: <name>
pr: <url or empty>
blocked_by: [T-001]
blocked_reason: needs your G3 approval   # optional; "HARD: <one line>" = hard stop at the fix-round cap
roles: ["Pipeline engineer"]             # from Roles.md; inline list, items double-quoted
skills: ["addyosmani/agent-skills:skills/ci-cd-and-automation"]   # skill keys, at most 3, most relevant first; bin/build adds their text to the brief
verify_skills: ["petrkindlmann/qa-skills:skills/<name>"]          # at most 1; given to the verifier (bin/skills brief --field verify_skills)
updated: YYYY-MM-DD
# written by bin/telemetry, never by hand or a model:
tokens_total: 0
cost_usd: 0          # API-equivalent USD at OpenRouter list prices, not your bill
attempts: 0          # builder runs (a fallthrough chain is one attempt)
fix_rounds: 0
fallthroughs: 0
turn_limit_stops: 0  # builder runs cut off at the turn limit (reason starts with "turn limit")
resumes: 0           # of those, resumed in the same session; a resume never adds a fix round
review_rounds: 0     # distinct reviewer attempts (one per bin/review run)
idle_min: 0          # ESTIMATE of minutes nobody worked: gaps over 20 min between ledger rows, minus 20 each. Rows are written when a step ends and the longest builder run seen was 14 minutes, so a long run can read as idle
spend_warning: false # cost_usd > [telemetry].spend_warn_usd; board shows ⚠ $x. Never pauses work.
budget_used: "0/3 attempts, 0/60 min, $0.00/$6.00"  # failure budget so far (forgelib/budget.py); counts of same errors, tier escalations and infra fall-throughs appear only when not zero. Cost here is ledger rows only (cost_usd above also counts transcripts)
last_error_signature: ""  # 16 hex characters: the last failing check's test ids + error type + first message line, noise stripped
elapsed_min: 0       # ACTIVE minutes (first start to last ledger row, minus idle gaps), the figure max_wall_minutes is checked against
last_event: ""       # the newest ledger row in plain words, redacted, at most 140 characters: "build attempt 2 failed: test_x · AssertionError: boom". The board's Now section shows it
# written by a budget stop (bin/build, bin/ralph), not by telemetry: status: blocked, needs_user: true, blocked_reason: "HARD: BUDGET STOP ...",
# stop_reason: po-decision, and a "## Escalation" section (the stop in at most 10 lines, five options, a recommendation)
```
Scheduler fields (written by `bin/lanes` and `bin/runner` through the vault's hash guard, read by `forgelib/vault.py:lane_fields`; a wrong shape counts as the default):
```
needs_user: false        # true = a person must decide; the scheduler never launches, relaunches, recovers or escalates it
escalations: 0           # Opus escalations spent (0 or 1); counted before the call, so a crash cannot grant a second. The reply needs 2-3 hypotheses and a stated change for a retry (README, "Change before retry")
lane_relaunches: 0       # times a runner that died mid-Task was started again (hard block at 2)
data_gate: ""            # a project marker, never a path: the Task writes a data gate that `[lanes.<project>].gate_check` reads
wave: 1                  # free-form planning label; shown, never acted on
pr_merged: ""            # set by the project when the PR merged outside Forge
```

A Task body must work as a cold start: parent Story and Epic, acceptance criteria, `blocked_by`, test seam, tier with reason.

Telemetry: `bin/telemetry` keeps a block between `<!-- forge:telemetry … -->` markers at the end of the Task note with three folded callouts: `> [!abstract]- Usage` (tokens and $ per phase/model; `~` = estimated), `> [!warning]- Failures and iterations` (failed, errored and fallthrough calls; verifier verdicts), `> [!note]- Lessons` (≤3 bullets, drafted by Haiku at Task end; its tokens are logged). The raw ledger lives in `~/.local/state/forge/usage/`, never in a repo, the vault or a PR body. Roll-ups (per Epic, per project, top 5 Tasks) are Dataview queries on these fields.

Board notes contain queries only; no copied data. Updating a Task's frontmatter updates every view. On merge: `status: done`, `pr:` set.

Dataview is optional (the notes are readable without it); boards need it with "JavaScript queries" enabled. `bin/checks` only checks the plugin folder exists and warns.
