# Cleanup candidates (read-only audit, 2026-11-30)

Nothing was deleted, moved or changed. Every number below comes from `du`, `git worktree list` and `git for-each-ref`. The commands are for you to run, one at a time, after the "safe after" condition is true.

Limits of this audit: `ls` of `~` and `~/projects` was refused (outside this session's allowed folders), so I found items by exact names and `du` wildcards instead. A folder with an unexpected name would be missed. Whether a worktree has uncommitted work was not checked (the audit allowed only the four read-only tools). Check with `git -C <folder> status --short` before removing one.

Total of everything below: about 1.7 GB, of which 1.6 GB is the skills backup.

## 1. Git worktrees of forge

| Folder | Branch | Size | What it is |
|---|---|---|---|
| ~/.claude/skills/forge | master (6f4f966) | 52M | The LIVE forge. Never remove. |
| ~/forge-upgrade | feat/v2-upgrade (1bd1804) | 6.1M | This upgrade. Keep until the merge is shipped and you are happy with it. |
| ~/forge-v2fix | feat/v2-fixes (c58d83d) | 2.3M | Worktree for the v2-fixes work. Already merged into feat/v2-upgrade (a4f23bb). |
| ~/projects/_forge-wt-scope | checks-per-project-scope (6cba24f) | 932K | Worktree for the per-project checks scoping. Its change was cherry-picked into the upgrade as ed33417. |

No `wt-S*` folders were found under ~/projects (the wildcard matched nothing).

### ~/forge-v2fix
- Safe to remove after: `git -C ~/forge-v2fix status --short` prints nothing, and you have shipped the merge of feat/v2-upgrade (so nothing still points at it).
- Remove the worktree only (the branch stays, see section 2):
  `git -C ~/.claude/skills/forge worktree remove ~/forge-v2fix`

### ~/projects/_forge-wt-scope
- Safe to remove after: `git -C ~/projects/_forge-wt-scope status --short` prints nothing. Its commit is already in the upgrade, so the work is not lost.
- Command: `git -C ~/.claude/skills/forge worktree remove ~/projects/_forge-wt-scope`

### ~/forge-upgrade
- Safe to remove after: the merge to master is shipped and checked, and the rollback window in the ship checklist has passed. Do not remove before then.
- Command (later): `git -C ~/.claude/skills/forge worktree remove ~/forge-upgrade`

## 2. Branches and tags

"Merged" means git sees the branch tip as an ancestor of feat/v2-upgrade.

| Ref | Kind | Points at | Merged into feat/v2-upgrade? | Note |
|---|---|---|---|---|
| master | branch | 6f4f966 (2026-11-16) | yes | The live forge. Keep. |
| feat/v2-upgrade | branch | 1bd1804 | itself | Keep until shipped. |
| feat/v2-fixes | branch | c58d83d | yes | Merged by a4f23bb. |
| checks-per-project-scope | branch | 6cba24f (2026-11-13) | NO, by ancestry | Not an ancestor, because it was cherry-picked as ed33417 (a different commit with the same change). |
| archive/feat-v2-fixes-codex | tag | dab7633 (2026-11-16) | NO | An archive of the Codex fixes branch. The upgrade has no ancestor link to it. |
| forge-stable | tag | 6f4f966 | yes | The pin that the C12 dogfood guard reads. Do NOT remove. It is the pin; at ship time you move it with the tag command in the ship checklist. |

### feat/v2-fixes (branch)
- Safe to remove after: its worktree ~/forge-v2fix is removed (section 1) and the upgrade is shipped.
- Command: `git -C ~/.claude/skills/forge branch -d feat/v2-fixes` (`-d` refuses if the branch is not merged into the branch you are on, so run it from master after the merge ships).

### checks-per-project-scope (branch)
- Safe to remove after: the worktree ~/projects/_forge-wt-scope is removed, and you have confirmed ed33417 in the upgrade holds the same change (`git -C ~/forge-upgrade show ed33417 --stat`).
- Command: `git -C ~/.claude/skills/forge branch -D checks-per-project-scope`. It needs `-D` (force) because git cannot see that the work was cherry-picked. Only do it after the confirmation above.

### archive/feat-v2-fixes-codex (tag)
- Safe to remove after: you decide the Codex-branch work is not needed. Nothing in the upgrade contains it, so deleting the tag could make that history unreachable. Keep it unless you are sure.
- Command (only if sure): `git -C ~/.claude/skills/forge tag -d archive/feat-v2-fixes-codex`

## 3. Scratch, archive, backups, runbook and lane folders

| Item | Size | What it is |
|---|---|---|
| ~/scratch | 600K | Throwaway test area (the forge-testbed lives here). |
| ~/_archive | 27M | Two dated archive folders: 2026-11-29 (23M) and 2026-11-30 (3.5M). |
| ~/backups | 996K | Older backups: orchestra-scripts-2026-10-26 (36K), orchestrator-lean-2026-10-26 (48K), shadow-20261013.zip (908K). |
| ~/forge-runbook-2026-11-30 | 44K | Overnight runbook 1 (logs, reports). |
| ~/forge-runbook-2026-11-30b | 328K | Runbook 2. |
| ~/forge-runbook-2026-11-30c | 472K | Runbook 3. |
| ~/forge-runbook-2026-11-30d | 80K | Runbook 4. |
| ~/forge-runbook-2026-11-30e | 532K | Runbook 5. |
| ~/forge-runbook-2026-11-30f | 44K | Runbook 6, the one running now. Do not touch. |
| ~/forge-lane-2026-11-30 | 112K | Lane files (design notes, worker transcripts, ctx). |

Everything in this section is small except ~/_archive. The runbook and lane folders hold the evidence the decisions in proposals/overnight-decisions.md point to (for example check-c10.txt, check-c12.txt, step7a-fix-build.txt), so keep them until you have read the morning report and shipped.

### ~/scratch
- Safe to remove after: you no longer need the testbed (the C-change proofs are recorded in the reports).
- Command: `rm -rf ~/scratch/forge-testbed` removes only the testbed; to remove all of it, `rm -rf ~/scratch`. Run `du -sh ~/scratch` first to see that nothing new landed there.

### ~/_archive
- It is already your archive, so nothing is urgent. Safe to remove after: you have looked inside (`ls ~/_archive/2026-11-29`) and no longer want those files.
- Command (per folder): `rm -rf ~/_archive/2026-11-29`

### ~/backups
- Safe to remove after: you confirm nothing depends on them (October backups, older than the v2 work).
- Commands: `rm -rf ~/backups/orchestra-scripts-2026-10-26 ~/backups/orchestrator-lean-2026-10-26` and `rm ~/backups/shadow-20261013.zip`

### Runbook and lane folders (~/forge-runbook-2026-11-30 through e, ~/forge-lane-2026-11-30)
- Safe to remove after: the upgrade is shipped, the rollback window has passed, and you have read the reports you want to keep. Not f (still in use).
- Command: `rm -rf ~/forge-runbook-2026-11-30 ~/forge-runbook-2026-11-30b ~/forge-runbook-2026-11-30c ~/forge-runbook-2026-11-30d ~/forge-runbook-2026-11-30e ~/forge-lane-2026-11-30`

## 4. Prompt and loose files in ~

Only these two were found (by wildcard, so a file with a different name would be missed):

| File | Size | Note |
|---|---|---|
| ~/forge-upgrade-prompt.md | 16K | The original upgrade prompt. The overnight sessions could not read it (see overnight-decisions rows 19, 21, 27). Keep it until you have cross-checked C6 and C12 against it. |
| ~/forge-map-epic.md | 8K | A map of the epic. Nothing in this repo refers to it, so I do not know whether it is still used. |

- Safe to remove after: the cross-check against the prompt is done and you have shipped.
- Commands: `rm ~/forge-upgrade-prompt.md` and `rm ~/forge-map-epic.md` (look at the second one first).

## 5. The skills backup from 11 November

| Item | Size |
|---|---|
| ~/.claude/skills-backup-20261111 | 1.6G |

This is the biggest item by far, about 95% of the total. It was found by name (`skills-backup-20261111`); it is dated 2026-11-11, before the v2 work, so it is a copy of the skills as they were then. I did not look inside it, so I do not know whether it holds the live forge's older state only or other skills too.

- Safe to remove after: the upgrade is shipped and has run on a real project without trouble, so the live forge is known good, and you have looked inside (`ls ~/.claude/skills-backup-20261111`) and found nothing you need. It is also your last copy from before v2, so if you want a safety net keep it until the rollback window in the ship checklist has passed.
- Command: `rm -rf ~/.claude/skills-backup-20261111`
- Cheaper option: keep a compressed copy first, `tar -czf ~/backups/skills-backup-20261111.tar.gz -C ~/.claude skills-backup-20261111`, check it, then remove the folder.

## Suggested order

1. Now, no risk: nothing. (The audit changed nothing.)
2. After the ship: remove the two extra worktrees (section 1), then the feat/v2-fixes branch and the checks-per-project-scope branch (section 2).
3. After the rollback window: runbook and lane folders, scratch, the skills backup, then ~/forge-upgrade.
4. Keep: master, feat/v2-upgrade until shipped, the forge-stable tag, and the archive tag unless you are sure.
