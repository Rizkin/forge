# Stage 1: Shape

Goal: decide whether and what to build. Ends at **G1 (HARD)**: go / no-go / reshape.

Judgment work runs on Opus. Fully interactive.

Read this project's recorded outcome reviews before shaping (done Epics' `outcome` and `outcome_findings`; `bin/outcome due --project <project>` lists the unreviewed): defect → a risk line or a bug ticket, scope gap → the wedge or scope, design gap → a premise or a De-risk spike, wrong assumption → the premise challenge.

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

A draft `Forge/<project>/Epic-<slug>.md` in the vault (<=40 lines, `templates/epic.md`). Its `## Brief` section is what G1 approves, one line per field: outcome (one user-visible sentence); user and trigger; success measure; constraints (hosting, cost, privacy, latency, irreversible actions; `none` where there is none); exclusions; top risks, 1 to 3; appetite (time and cost); review date (YYYY-MM-DD). The prior-art decision is its `## Prior art` section. Problem, wedge, premises, scope mode and deferrals go in the other sections. `bin/priorart check` also refuses a brief with a missing, extra or unfilled field.

Then **G1**: show the `## Brief` and `## Prior art` sections as written, plus any `waived:` lines from the check, so the user judges the fields and the links. Recommend go / no-go / reshape, then wait. On go, set `prior_art_approved` in the Epic frontmatter to the `hash:` the check printed; it covers the brief and the prior art. Stage 2 starts only after `bin/priorart check --project <project> --epic <slug> --approved` exits 0. A refusal there means the brief or the prior art changed after G1, so present it at G1 again.
