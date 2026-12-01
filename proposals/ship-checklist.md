# Ship checklist: feat/v2-upgrade into master (prepared 2026-11-30)

Nothing in sections 2 and 3 has been run. Only read-only commands were used to write this file.

## 1. Pre-checks run now

| Check | Result |
|---|---|
| `python3 -m pytest tests` | 1383 passed, 1 skipped, 0 failed (292 s). The live-config guard passed. |
| `git status` | On feat/v2-upgrade, working tree clean. |
| `git rev-list --count master..feat/v2-upgrade` | 110 commits on the branch that master does not have. |
| `git merge-tree --write-tree master feat/v2-upgrade` | Clean. It printed one tree id (9773dc17a8dc...) and no conflicting files. |
| `git log feat/v2-upgrade..master --oneline` | Empty. Master has nothing the branch lacks, so the merge adds the branch's 110 commits on top of master as it is now (master 6f4f966, branch a1e8ee6). |

Not checked, because the command was refused in this session: the live forge clone's own state (`git -C ~/.claude/skills/forge status`) and the list of existing tags. Check both yourself before step (a):

    git -C /home/rizwa/.claude/skills/forge status --short --branch
    git -C /home/rizwa/.claude/skills/forge tag --list

The live clone must be clean and on master, and the tags `pre-v2-master` and `forge-stable` must not exist yet, or the tag commands below will fail.

Where to run the merge: per the spec, the live forge at ~/.claude/skills/forge is the master checkout. Git will not let a second worktree check out master while the live clone has it. So steps (a) to (c) are written with `git -C /home/rizwa/.claude/skills/forge`, which runs in the live clone. If the status check above shows the live clone is not on master, stop and ask.

## 2. Ship steps, in order

### (a) NOT RUN, needs PO approval: safety tag of today's master

    git -C /home/rizwa/.claude/skills/forge tag pre-v2-master master

Check: `git -C /home/rizwa/.claude/skills/forge rev-parse pre-v2-master` must print 6f4f9667ea34445578959f0f4d652b1a7176e306.

### (b) NOT RUN, needs PO approval: merge feat/v2-upgrade into master

    git -C /home/rizwa/.claude/skills/forge checkout master
    git -C /home/rizwa/.claude/skills/forge merge --no-ff feat/v2-upgrade -m "merge feat/v2-upgrade: forge v2 (C1-C12: failure budget, change before retry, standup line, acceptance examples, readiness check, acceptance pack, prior-art gate, G1 brief, G4 sign-off, outcome review, roles, dogfood guard)"

The dry run says this is conflict free. Because the live clone is the master checkout, this merge also updates the live install in place.

### (c) NOT RUN, needs PO approval: forge-stable tag on the merged master

    git -C /home/rizwa/.claude/skills/forge tag forge-stable master

Create it only after the merge, on the merged master, never on today's live copy (your decision, overnight-decisions row 22). The guard reads whichever commit the tag points to. Once the tag exists, the pin guard blocks every preflight if the live copy drifts or has local edits, so do not edit the live clone after this step without moving the tag (step g).

### (d) NOT RUN, needs PO approval: push master and the tags

    git -C /home/rizwa/.claude/skills/forge push origin master
    git -C /home/rizwa/.claude/skills/forge push origin pre-v2-master forge-stable

No force push. Check `git -C /home/rizwa/.claude/skills/forge remote -v` first. I could not confirm which remote this clone has.

### (e) NOT RUN, needs PO approval: add the [budget] lines to ~/.config/forge/config.toml

The budget is UNCALIBRATED. `bin/budget calibrate` was never run (it needed approval an unattended session could not get), so no per-tier numbers exist and the done-Task count is unknown. The placeholders from the spec apply. Add this block to the end of ~/.config/forge/config.toml by hand (this is the only file in this checklist outside the repo):

    # UNCALIBRATED placeholders (fewer than 10 done Tasks measured); replace with p90 values once calibrated
    [budget]
    max_attempts = 3
    max_identical_errors = 2
    max_tier_escalations = 1
    max_infra_fallthroughs = 2
    max_wall_minutes = 60
    max_cost_usd = 6.0

These are the same values as the built-in defaults in README "Failure budget", so adding the block changes nothing today. It makes them visible and editable. Per-tier overrides are optional; README describes them. To calibrate later, follow proposals/budget-calibration.md ("To finish"): run `python3 bin/budget calibrate <usage dir>` (read-only) and apply the 10-done-Tasks rule.

### (f) NOT RUN, needs PO approval: re-record any live-vault acceptance pack, once per Story

Every acceptance pack recorded before cdbd63e has no `forge:bound` line. `bin/acceptance check` now refuses those packs on purpose (fail closed), so each one must be re-recorded once. I could not read the live vault, so I do not know which Stories have a pack. Find them (a Story note with an acceptance pack section), then for each Story:

    /home/rizwa/.claude/skills/forge/bin/acceptance record --project <PROJECT> --story <STORY> --input <FACTS.json> --by verifier
    /home/rizwa/.claude/skills/forge/bin/acceptance check --project <PROJECT> --story <STORY>

Run after the merge, so the live bin/ has the binding. The facts file is the verifier's fresh end-to-end result for each approved example. It is not the builder's. Record only for Stories whose Tasks are all done; `record` refuses otherwise. If no Story has a pack, skip this step.

### (g) NOT RUN, needs PO approval: update the live install later, and move forge-stable afterwards

Right after (b) and (c), the live copy is already at the pin, so nothing is needed. For any later update (pull or merge new commits into the live clone), the pin guard will refuse every preflight until the tag moves. Its message, exactly as the code prints it:

- hint (the command): `git -C /home/rizwa/.claude/skills/forge tag -f forge-stable HEAD`
- with local edits: `live copy has local edits: <first changed file>; commit or stash them first, then run the fix to move the tag`
- with a new commit: `live copy is at <10 chars>, the forge-stable pin is <10 chars>; forge updated on purpose? run the fix to move the tag, else check out forge-stable there`

Order for an update:

    git -C /home/rizwa/.claude/skills/forge status --short
    git -C /home/rizwa/.claude/skills/forge merge --ff-only origin/master
    git -C /home/rizwa/.claude/skills/forge tag -f forge-stable HEAD
    git -C /home/rizwa/.claude/skills/forge push -f origin forge-stable

Run the tag move only when the update was on purpose and the status is clean. The last line is needed only if the tag was pushed in (d), and a forced tag push is a PO decision on its own. Then run `/home/rizwa/.claude/skills/forge/bin/checks` and confirm `live-forge-pinned` passes.

## 3. Rollback, if the merge goes wrong

Nothing is lost: pre-v2-master points at master as it was (6f4f966), and the branch itself is untouched.

Before anything is pushed (the usual case):

    git -C /home/rizwa/.claude/skills/forge status --short
    git -C /home/rizwa/.claude/skills/forge merge --abort

`merge --abort` only works while the merge is stopped part way. If the merge already completed, return master to the tag:

    git -C /home/rizwa/.claude/skills/forge checkout master
    git -C /home/rizwa/.claude/skills/forge reset --hard pre-v2-master
    git -C /home/rizwa/.claude/skills/forge tag -d forge-stable

`reset --hard` throws away the merge commit and any uncommitted edits in that clone, so run `status` first and show the raw output before running it. Use it only with your yes.

After a push (step d), do not force push. Make a new commit that undoes the merge, and push that:

    git -C /home/rizwa/.claude/skills/forge revert -m 1 <merge commit>
    git -C /home/rizwa/.claude/skills/forge push origin master

If forge-stable was already pushed, deleting it needs your separate decision: `git -C /home/rizwa/.claude/skills/forge push origin :refs/tags/forge-stable`. After any rollback, re-run `bin/checks` and the test suite (`python3 -m pytest tests`) in the live clone.

## 4. Decisions the PO still owes

From proposals/overnight-decisions.md (rows marked confirmed on 2026-11-30 are settled; these still need you):
- C1 calibration: not produced. Say whether to run `bin/budget calibrate` and apply the result, or ship with the UNCALIBRATED placeholders (step e).
- Live run: the fresh `claude -p` session was not run. The live vault evidence for C4 to C8 failed in the last two runbooks. G1 and G2 are PO moments and cannot be proved unattended (backlog), so an interactive proof session is still open.
- C6: the build was verified without the original prompt spec (~/forge-upgrade-prompt.md was unreadable). You cross-check C6 against the spec.
- C12 names (FORGE_SECRETS, FORGE_PREFLIGHT_TEST, FORGE_TRANSCRIPTS, FORGE_LIVE, `live-forge-pinned`) are the builder's choice. Rename them if you want.
- C12 tag: you create `forge-stable` at ship time (step c). The check stays optional until the tag exists, then escalates itself.
- C10: template_version stays 3 (row 23). Bump to 4 and update two Board tests if any live board was rendered from the buggy version.
- C10's and C6's read-only checkers died in earlier runbooks, later superseded by runbook 3. C10's own review was never rerun after that.
- C6 stale-pack fix needs the packs re-recorded once (step f).

From proposals/backlog.md, marked pending your confirmation:
- C12: a separate `git clone` of forge is not detected as a forge target (called SMALL). Fix or accept.
- C3: the minutes crossing can be missing from the standup line in one timing case (called SMALL). Fix or accept.
- C6: build and verify minors (the "never the builder" name check is not authentication; a hand-made second pack stays stale; G4 checks only the sign-off record, not the pack).
- Live G1 run findings: enforce "red checks at Shape start" in code with a waiver path, and a way to prove G1 and G2 live with you present.
- Not reviewed minors: C1 (stop_reason never cleared on resume, cost counts differ, approving the runner stop reruns the same build), C2 (four minors), C3 (six minors), C6 and C12 fixes (four minors), Astra v2-fixes fixes (two minors).
- Deferred by you earlier: C7 minors, C8 minors, C11 minors. They are listed but not blocking.
- G4 hook: G4 runs only where Stage 6 calls `bin/signoff`. Hook it into a release script once one exists.
- Overnight allow rule `FORGE_CONFIG=/home/rizwa/scratch/*` had a wildcard in a variable value. Use exact values.
- bin/review: `--base` defaults to `main` but this repo uses `master`, and it cannot review plain text.
- Docs: README and prerequisites text for the pin refusal still lack the tag-move command. `bin/checks --render-docs` writes into the live vault, so it was not run.
