# Forge usage guide: what changed after the v2 upgrade

For the product owner. Plain words. Sourced from README, SKILL, stages, reference,
templates and the runbook reports. Not live until you merge the branch.

Same six stages and hard gates. New: forge stops loops itself, shows examples
not test seams, looks for existing solutions first, and asks sign-off at release.

## When a Task keeps failing (C1, C2)
- Every builder attempt is counted. Forge stops the Task when any limit is hit:
  3 attempts, the same error twice, 1 move to a stronger model, 2 outage
  fall-throughs, 60 active minutes, or $6 (Tier 4: 2 attempts, $3).
- A quota or outage that moves work to another route is logged separately and
  does not use up an attempt. It has its own cap.
- These numbers are placeholders ("UNCALIBRATED"). Real ones need 10 done
  Tasks; the calibration run has not worked yet. You add the lines to your own
  config; forge never edits it.
- A retry must say what is different this time (new evidence, narrower scope,
  a different approach, more context). With no statement, forge refuses it.
- Escalation only goes up to a stronger model, never sideways, and only after
  a short diagnosis with 2-3 ranked guesses.

### The stop and how to answer it
The Task is marked blocked, "needs your decision". Forge prints and writes a
block of at most 10 lines: what was tried, the failing error in plain words,
the likely cause, five options and a recommendation.
- Likely cause is one of five: ticket too big, spec unclear, missing
  dependency or access, environment, beyond the model's ability.
- Options: split, re-scope, simplify, defer, kill.
- You reply with one of them (or "go with your recommendation"). Other Tasks
  that do not depend on it keep going.
- Approving a stop without changing the ticket or the limits only reruns the
  same build and is refused again. Change something first.

## The board's "Now" line (C3)
The top of the board lists one line per active Task: id, stage, budget used,
minutes, the last event in words, and "BLOCKED: needs your decision" when it
waits for you. The same line prints in the lane log when a Task passes 50% and
100% of any budget. A chat message at 100% is not built yet.

## G1: the fixed brief and prior art (C7, C8)
G1 now shows a brief with fixed fields: outcome (one sentence), user and
trigger, success measure, constraints, exclusions, 1-3 risks, appetite, and a
review date. You also see a short table per capability: build, buy, adapt or
reuse, with links to what the searches found, and why.
- G1 will not be offered until forge's own check accepts both.
- If a search source was down, forge shows that and asks whether you waive it.
  Only your explicit words count as a waiver.
- Change the brief or the table after you said go, and you must approve again.
- For personal tools the success measure can be simple ("I used it 5 times and
  it did X").

## G2: examples you can read (C4, C5)
- For each Story you see 3-7 plain examples (Given/When/Then or "when ... the
  system shall ..."), each with what you would see that proves it, and a
  recommended answer so you can reply "accept all".
- Test seams (the technical hooks tests use) stay in the spec. You do not
  approve them; the tech-lead role does.
- Each Task gets a readiness score out of 8 and a path, full or light. Below
  6 of 8 it is flagged to you. Full path means 3 or more of: 3+ files, 4+
  criteria, crosses a boundary, changes data or a public interface, several
  agents, regulated code.
- G2 is asked in small steps, one question at a time. Say "details" to see
  roles, the pipeline and the ticket table.
- Too-large Tasks: if the builder's plan is far over the expected file count,
  forge stops and proposes a split.
- After G2 builders change implementation only. Anything touching visible
  behaviour, examples, data or public interface, hosting or cost, or appetite
  stops and comes to you.

## Per Story: the acceptance pack (C6)
When a Story's last Task is done, a fresh verifier (never the builder) runs
every approved example on the real thing, across all the Story's Tasks. The
Story note gets a folded pack: a table of example, pass or fail, evidence in
words; the happy path and 1-2 error paths; and a line for behaviour nobody
approved. A failing example fails the Story, named in plain words. Unit tests
and CI are not shown to you as proof. A pack goes stale if the examples or the
Tasks change afterward; it must be re-recorded.

## G4: sign-off before release (C9)
Merging a Task stays automatic (verifier pass and green CI). Before a
user-visible release you see the acceptance packs and sign off. Forge records
who, when, any waived examples and a 3-line receipt. Setting: per Epic
(default) or per Story. Forge decides whether a release is user-visible and
says so. G3 (deploy, deletes) comes after G4. Today the check runs only when
Stage 6 calls it; wiring it into a release script is not built yet.

## Outcome review (C10)
On or after the brief's review date the board shows "outcome review due". You
say achieved, adjust or stop. Adjust and stop need at least one finding, sorted
as defect, scope gap, design gap or wrong assumption. The next Shape reads them.
Off per project with `outcome_review = false`.

## Roles and decision rights (C11)
README has the table. In short: only you change outcome, scope, appetite and
the examples. The architect role changes design inside the outcome. Builders
change implementation only; if they need more they end their reply with a
change request and forge stops, even if the tests pass. The verifier may reject
but not redesign. Security findings can block release.

## Working on forge itself (C12)
When the target is forge, preflight refuses unless forge runs from the pinned
live copy. The pin is a tag called `forge-stable`. You create it, on the merged
master at ship time. Until it exists, a normal project only gets a warning; once
it exists, drift or local edits in the live copy block every run. After you
update forge, the refusal prints the exact command to move the tag. A separate
clone of forge is not detected yet (backlog).

## What you do at ship time
1. Rerun the reviews and the live run with you present.
2. Merge the branch into master.
3. Create the `forge-stable` tag on master.
4. Add the `[budget]` lines to your config.
5. Re-record any live acceptance pack once.

## Known gaps
- The live gate run failed on evidence for C4-C8: gates G1 and G2 need you in
  the room, so an unattended run cannot prove them.
- Red checks at Shape start are an instruction, not enforced in code yet.
- C1-C3 were proved by tests on a scratch vault, not on the testbed.
