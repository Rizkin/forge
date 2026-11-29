# Stage 1: Shape

Goal: decide whether and what to build. Ends at **G1 (HARD)**: go / no-go / reshape.

Judgment work runs on Opus. Fully interactive.

## Pick gstack-derived lenses (state which and why)

- **Interrogate demand (office-hours):** ask one at a time, push for specifics, reject hand-waving.
  1. Demand reality: who has this pain now, what proof (money, time, workaround)?
  2. Status quo: what do they do today, what does it cost?
  3. Desperate specificity: name one real person/company who needs it this week.
  4. Narrowest wedge: the smallest thing someone would pay for or use daily.
  5. Observation: what surprised you watching real use?
  6. Future-fit: does the wedge grow into the vision, or dead-end?
- **Premise challenge:** list the premises the idea rests on; mark each verified / assumed. Assumed + load-bearing → becomes a De-risk spike.
- **Alternatives:** at least two other shapes (including "don't build / buy / reuse"), one line each with tradeoff.
- **Scope mode (plan-ceo-review):** recommend one. >15 files or sprawling → Reduction; greenfield → Expansion; added capability to existing → Selective Expansion; a fix → Hold.
  - Expansion/Selective: 10x check, platonic ideal, delight scan (up to 5 adjacent ~30-minute improvements, user picks Add / Defer / Skip each).
  - Hold: complexity check, flag if >8 files or >2 new services.
  - Reduction: cut to the minimum that proves the bet.
  - Temporal check: what must be true at hour 1, hours 2-3, hours 4-5, hours 6+.
- Deferrals go into the Epic's Deferred / Not-in-scope lines.

Run domain grilling (`reference/grilling.md`) on whatever remains fuzzy. Glossary terms land in the repo's `GLOSSARY.md` as they resolve.

## Prior art (build / buy / adapt / reuse)

Before G1, list the major capabilities in the Epic frontmatter (`capabilities: [..]`, `skill_work: true|false`). For each, search GitHub, the package registries for the stack, and existing SaaS and APIs; for skill or agent work, also Claude Code skill packs and plugin registries. Use only search tools this session already has; never add one without asking. Record every query in `Forge/<project>/Prior-art.md` (`templates/prior-art.md`), one per project, failures included. Write the Epic's `## Prior art` section (<=10 lines, `templates/epic.md`): capability → build / buy / adapt / reuse → evidence links (only links the recorded searches returned, or `no results`) → why.

Run `bin/priorart check --project <project> --epic <slug>`. G1 is not presented while it refuses, with one exception: a source whose searches all failed (offline, refused). Show that refusal at G1 and ask the user to waive it or wait for a retry. Only on the user's explicit waiver, add the entry the refusal prints to the Epic's `prior_art_waivers` list, ending in `<date> <their words>`, and run the check again. An entry covers that capability, that source and those failed searches only; any other or later failure needs a new waiver.

## Output

A shape brief (<=40 lines) in the vault: `Forge/<project>/Epic-<slug>.md` draft, with problem, wedge, premises, chosen scope mode, prior art, deferred list, top risks. Then **G1**: summarize in 8 lines, then show the `## Prior art` section as written and any `waived:` lines from the check, so the user judges the links; recommend go/no-go, wait. On go, set `prior_art_approved` in the Epic frontmatter to the `hash:` the check printed. Stage 2 starts only after `bin/priorart check --project <project> --epic <slug> --approved` exits 0; a refusal there means the prior art changed after G1, so present it at G1 again.
